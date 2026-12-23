import hashlib
import subprocess
import tarfile
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image, features
from pypdf import PdfReader, PdfWriter

from citrica.core import (
    Cancelled, ConversionError, Options, batch, by_name, common_formats, convert, images_to_pdf, merge_pdfs,
)
from citrica.runtime import program


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "foto com espaços.png"
    img = Image.new("RGBA", (160, 80), (240, 110, 40, 120))
    exif = Image.Exif()
    exif[315] = "Private Author"
    img.save(path, exif=exif)
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("fmt", ["png", "jpg", "webp", "tiff", "bmp", "gif", "avif", "heic", "pdf"])
def test_image_formats_and_original_preserved(image, fmt):
    if fmt == "avif" and not features.check("avif"):
        pytest.skip("Pillow sem AVIF (Windows ARM64)")
    original = digest(image)
    output = convert(image, fmt, opts=Options(max_width=80))[0]
    assert output != image
    assert digest(image) == original
    if fmt == "pdf":
        assert len(PdfReader(output).pages) == 1
    else:
        with Image.open(output) as result:
            assert result.size == (80, 40)
            assert 315 not in result.getexif()
            assert 34853 not in result.getexif()


def test_keep_metadata(image):
    output = convert(image, "jpg", opts=Options(strip_metadata=False))[0]
    with Image.open(output) as result:
        assert result.getexif()[315] == "Private Author"


def test_concurrent_same_name_never_clobbers(image):
    with ThreadPoolExecutor(max_workers=4) as pool:
        outputs = list(pool.map(lambda _: convert(image, "jpg")[0], range(8)))
    assert len(set(outputs)) == 8
    assert all(p.is_file() for p in outputs)


def test_cancel_leaves_no_output(image):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        convert(image, "jpg", cancel=cancel)
    assert list(image.parent.glob("*.jpg")) == []


def test_corrupt_input_cleanup(tmp_path):
    source = tmp_path / "broken.png"
    source.write_bytes(b"not an image")
    with pytest.raises(ConversionError):
        convert(source, "jpg")
    assert not list(tmp_path.glob(".citrica-*"))
    assert not list(tmp_path.glob("*.jpg"))


def test_animated_image_rejected_without_silent_frame_loss(tmp_path):
    source = tmp_path / "animated.gif"
    Image.new("RGB", (20, 20), "red").save(source, save_all=True,
                                         append_images=[Image.new("RGB", (20, 20), "blue")], duration=200)
    with pytest.raises(ConversionError, match="animada"):
        convert(source, "png")


def make_pdf(path, pages=2):
    with PdfWriter() as writer:
        for _ in range(pages):
            writer.add_blank_page(width=200, height=100)
        writer.add_metadata({"/Author": "Private"})
        writer.write(path)
    return path


def test_pdf_all_pages_and_merge(tmp_path):
    source = make_pdf(tmp_path / "a.pdf")
    second = make_pdf(tmp_path / "b.pdf", 1)
    outputs = convert(source, "png")
    assert len(outputs) == 2
    assert outputs[0].name == "a-p001.png"
    result = merge_pdfs([source, second])[0]
    assert len(PdfReader(result).pages) == 3
    stripped = convert(source, "pdf")[0]
    assert "/Author" not in PdfReader(stripped).metadata


def run_batch(paths, fmt, cancel=None):
    calls = []
    batch(paths, fmt, None, Options(), cancel or threading.Event(), lambda *call: calls.append(call))
    return calls


def page_colors(pdf):
    import pymupdf
    with pymupdf.open(pdf) as document:
        pixmaps = [page.get_pixmap(alpha=False) for page in document]
        return [pix.pixel(pix.width // 2, pix.height // 2) for pix in pixmaps]


def test_several_images_to_pdf_become_one_document_in_name_order(tmp_path):
    # The selection starts with the dragged file, as file managers send it.
    colors = {"Foto10.png": (0, 0, 255), "foto2.jpg": (0, 128, 0), "foto1.webp": (255, 0, 0)}
    for name, color in colors.items():
        Image.new("RGB", (80, 40), color).save(tmp_path / name, quality=100)
    calls = run_batch([tmp_path / name for name in colors], "pdf")
    assert calls == [(tmp_path / "foto1.webp", [tmp_path / "imagens.pdf"], "")]
    for found, expected in zip(page_colors(tmp_path / "imagens.pdf"),
                               [(255, 0, 0), (0, 128, 0), (0, 0, 255)], strict=True):
        assert all(abs(a - b) <= 6 for a, b in zip(found, expected))
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([*colors, "imagens.pdf"])
    assert run_batch([tmp_path / name for name in colors], "pdf")[0][1] == [tmp_path / "imagens (1).pdf"]


def test_other_selections_are_still_converted_file_by_file(tmp_path, image):
    second = tmp_path / "outra.png"
    Image.new("RGB", (20, 20), "red").save(second)
    assert [call[1] for call in run_batch([image, second], "jpg")] == [[image.with_suffix(".jpg")],
                                                                      [second.with_suffix(".jpg")]]
    assert run_batch([image], "pdf")[0][1] == [image.with_suffix(".pdf")]
    document = make_pdf(tmp_path / "documento.pdf")
    assert len(run_batch([second, document], "pdf")) == 2


def test_natural_name_order():
    names = ["IMG_10", "foto 2", "img_9", "foto", "2024-02", "10", "9"]
    assert [p.stem for p in by_name([Path(name + ".png") for name in names])] == [
        "9", "10", "2024-02", "foto", "foto 2", "img_9", "IMG_10"]


def test_joined_pages_fit_a4_keep_pixels_and_drop_private_metadata(tmp_path):
    exif = Image.Exif()
    exif[274] = 6  # A portrait photo stored sideways, as phones do.
    exif[315] = "Private Author"
    portrait, landscape, small = (tmp_path / f"{name}.jpg" for name in ("a", "b", "c"))
    Image.new("RGB", (4000, 3000), "red").save(portrait, exif=exif)
    Image.new("RGB", (4000, 1000), "blue").save(landscape)
    Image.new("RGB", (300, 200), "green").save(small)
    output = images_to_pdf([portrait, landscape, small])[0]
    reader = PdfReader(output)
    sizes = [(round(float(p.mediabox.width)), round(float(p.mediabox.height))) for p in reader.pages]
    assert sizes == [(595, 793), (842, 210), (300, 200)]
    assert [page.images[0].image.size for page in reader.pages] == [(3000, 4000), (4000, 1000), (300, 200)]
    assert b"Private Author" not in output.read_bytes()


def test_failed_image_is_named_and_leaves_no_partial_pdf(tmp_path, image):
    broken = tmp_path / "quebrada.png"
    broken.write_bytes(b"not an image")
    [(source, outputs, error)] = run_batch([image, broken], "pdf")
    assert source == broken and outputs == [] and "Nenhum PDF foi criado" in error
    with pytest.raises(ConversionError, match="quebrada.png"):
        images_to_pdf([image, broken])
    assert not list(tmp_path.glob("*.pdf")) and not list(tmp_path.glob(".citrica-*"))


def test_cancelled_join_leaves_no_output(tmp_path, image):
    cancel = threading.Event()
    cancel.set()
    assert run_batch([image, image], "pdf", cancel) == [(image, [], "Cancelado")]
    assert not list(tmp_path.glob("*.pdf")) and not list(tmp_path.glob(".citrica-*"))


def test_phone_photo_with_auxiliary_image_is_accepted(tmp_path):
    source = tmp_path / "celular.jpg"
    Image.new("RGB", (60, 40), "red").save(source, format="MPO", save_all=True,
                                           append_images=[Image.new("RGB", (30, 20), "gray")])
    with Image.open(source) as raw:
        assert raw.n_frames == 2
    with Image.open(convert(source, "png")[0]) as result:
        assert result.size == (60, 40)
    assert len(PdfReader(images_to_pdf([source, source])[0]).pages) == 2


def test_gnome_bridge_and_cli_join_images(tmp_path, monkeypatch, capsys):
    import sys
    from citrica.__main__ import main
    from citrica.desktop import request
    first, second = tmp_path / "a.png", tmp_path / "b.png"
    Image.new("RGB", (30, 20), "red").save(first)
    Image.new("RGB", (30, 20), "blue").save(second)
    def pdf_label(paths):
        items = request({"op": "capabilities", "paths": paths})["items"]
        assert "pdf" in [item["id"] for item in items[:7]], "PDF precisa estar na primeira página da roda"
        return next(item["label"] for item in items if item["id"] == "pdf")
    assert pdf_label([str(first), str(second)]) == "PDF único"
    assert pdf_label([str(first)]) == "PDF"
    result = request({"op": "convert", "format": "pdf", "paths": [str(second), str(first)]})
    assert result == {"outputs": [str(tmp_path / "imagens.pdf")], "errors": [], "cancelled": False, "joined": 2}
    # The command line keeps the typed order, and --to still converts one by one.
    monkeypatch.setattr(sys, "argv", ["citrica", str(second), str(first), "--merge-pdf"])
    assert main() == 0
    joined = Path(capsys.readouterr().out.strip())
    assert joined.name == "imagens (1).pdf"
    blue, red = page_colors(joined)
    assert blue[2] > 200 > blue[0] and red[0] > 200 > red[2]
    monkeypatch.setattr(sys, "argv", ["citrica", str(first), str(second), "--to", "pdf"])
    assert main() == 0
    assert (tmp_path / "a.pdf").is_file() and (tmp_path / "b.pdf").is_file()


def test_encrypted_pdf(tmp_path):
    source = tmp_path / "secret.pdf"
    with PdfWriter() as writer:
        writer.add_blank_page(200, 100)
        writer.encrypt("secret")
        writer.write(source)
    with pytest.raises(ConversionError, match="senha"):
        convert(source, "png")


def test_subtitle_roundtrip(tmp_path):
    source = tmp_path / "legenda.srt"
    source.write_text("1\n00:00:01,000 --> 00:00:02,500\nOlá Linux!\n\n2\n00:00:03,000 --> 00:00:04,000\nCítrica.\n")
    vtt = convert(source, "vtt")[0]
    assert vtt.read_text().startswith("WEBVTT\n\n00:00:01.000")
    srt = convert(vtt, "srt")[0]
    assert "2\n00:00:03,000 --> 00:00:04,000\nCítrica." in srt.read_text()
    assert convert(vtt, "txt")[0].read_text() == "Olá Linux!\n\nCítrica.\n"


def test_text_to_pdf_paginates(tmp_path):
    import pymupdf
    source = tmp_path / "long.txt"
    source.write_text("Olá Linux — ç ã é <script>\n" * 200, encoding="utf-8")
    output = convert(source, "pdf")[0]
    with pymupdf.open(output) as doc:
        assert len(doc) > 1
        text = "".join(page.get_text() for page in doc)
        assert text.count("Olá") == 200
        assert "<script>" in text


def test_archive_roundtrip(tmp_path):
    source = tmp_path / "a.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("pasta/", b"")
        archive.writestr("pasta/olá.txt", "olá linux")
    tgz = convert(source, "tar.gz")[0]
    output = convert(tgz, "zip")[0]
    with zipfile.ZipFile(output) as archive:
        assert archive.read("pasta/olá.txt").decode() == "olá linux"


@pytest.mark.parametrize("name", ["../escape.txt", "/tmp/escape.txt", "folder/../../escape", "C:\\escape"])
def test_archive_rejects_unsafe_paths(tmp_path, name):
    source = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr(name, "evil")
    with pytest.raises(ConversionError, match="inseguros"):
        convert(source, "tar")


def test_archive_rejects_links(tmp_path):
    source = tmp_path / "links.tar"
    with tarfile.open(source, "w") as archive:
        info = tarfile.TarInfo("link")
        info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
        archive.addfile(info)
    with pytest.raises(ConversionError, match="links"):
        convert(source, "zip")


def test_unknown_format_and_invalid_options(image):
    with pytest.raises(ConversionError):
        convert(image, "../../oops")
    with pytest.raises(ValueError):
        Options(quality=101)
    assert common_formats([]) == []


@pytest.mark.skipif(not program("ffmpeg"), reason="FFmpeg not installed")
def test_real_audio_video_and_shell_metacharacters(tmp_path):
    audio = tmp_path / "$(touch SHOULD_NOT_EXIST); música.wav"
    subprocess.run([program("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.3",
                    str(audio)], check=True)
    output = convert(audio, "mp3")[0]
    assert output.stat().st_size > 100
    video = tmp_path / "clip.mp4"
    subprocess.run([program("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "color=c=orange:s=64x48:d=0.3",
                    "-c:v", "libx264", str(video)], check=True)
    webm = convert(video, "webm")[0]
    assert webm.stat().st_size > 100
    assert not Path("SHOULD_NOT_EXIST").exists()


@pytest.mark.skipif(not program("libreoffice"), reason="LibreOffice not installed")
def test_office_real_roundtrip(tmp_path):
    source = tmp_path / "document.rtf"
    source.write_text(r"{\rtf1\ansi Hello Linux}")
    docx = convert(source, "docx")[0]
    assert zipfile.is_zipfile(docx)
    pdf = convert(docx, "pdf")[0]
    assert len(PdfReader(pdf).pages) == 1


@pytest.mark.skipif(not program("ffmpeg"), reason="FFmpeg not installed")
def test_media_cannot_follow_remote_playlist(tmp_path, monkeypatch):
    import citrica.core as core
    real_run = core.run_process

    def force_hls_demuxer(args, cancel, timeout=1800):
        # Newer FFmpeg rejects disguised playlists even before checking protocols.
        # Force its playlist reader so this test specifically verifies our whitelist.
        index = args.index("-i")
        return real_run(args[:index] + ["-f", "hls"] + args[index:], cancel, timeout)

    monkeypatch.setattr(core, "run_process", force_hls_demuxer)
    source = tmp_path / "disguised.mp4"
    source.write_text("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:1\n"
                      "#EXTINF:1,\nhttp://127.0.0.1:9/segment.ts\n#EXT-X-ENDLIST\n")
    with pytest.raises(ConversionError, match="not on whitelist|Protocol.*not found"):
        convert(source, "mp3")
