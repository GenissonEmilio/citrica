# Cítrica no Windows

Alvo: Windows x64, com o mesmo fluxo de arrastar → Shift → roda → soltar. O aplicativo permanece na bandeja. A versão Linux 0.7.0 usa a extensão do GNOME 46/50/51 com Wayland.

## Instalar e abrir

**[Instale pela Microsoft Store](https://apps.microsoft.com/detail/9nv389wmrjnc?hl=pt-BR&gl=BR)** e abra **Cítrica** pelo menu Iniciar. O aplicativo está disponível na loja desde 29/10/2026. O canal MSIX inclui os motores descritos abaixo, usa preferências próprias e oferece inicialização automática pelas configurações do aplicativo ou do Windows. [Detalhes e testes do MSIX](WINDOWS-STORE.md).

Como alternativa, a [release 0.7.0](https://github.com/GenissonEmilio/citrica/releases/tag/v0.7.0) oferece o [instalador Windows](https://github.com/GenissonEmilio/citrica/releases/download/v0.7.0/citrica-0.7.0-windows-x86_64-setup-unsigned-test.exe), terminado em `setup-unsigned-test.exe`. Consulte o estado dos builds e dos testes desta atualização em [Validação 0.7.0](VALIDACAO-0.7.0.md). Os arquivos do GitHub continuam sem assinatura pública.

Os arquivos da 0.7.0 mantêm `unsigned-test` no nome para identificar o estado da assinatura. O instalador usa a conta atual, cria a entrada no menu Iniciar e adiciona **Enviar para → Cítrica** no Explorer. Atalho na área de trabalho e inicialização automática são opcionais.

A assinatura Authenticode e a reputação do SmartScreen são verificações diferentes. O relatório `citrica-windows-signing.json` informa se aquele pacote está assinado; um candidato marcado `unsigned` ainda pode exibir **Editor desconhecido**. Não desative o Defender, SmartScreen ou Smart App Control. Consulte [assinatura e distribuição](WINDOWS-SIGNING.md) para os caminhos de certificação/loja e os limites dessa validação.

Alternativa: extraia **todo** o ZIP portátil e abra `Citrica/Citrica.exe`. Mantenha `_internal` ao lado do executável. Não é preciso instalar Python. Abra com permissões normais, no mesmo nível do Explorer; executar o aplicativo como administrador pode impedir o arraste entre as janelas.

O aplicativo no menu abre a janela do Cítrica, que converte arquivos soltos, colados ou escolhidos; **Configurações** fica no canto superior. Fechar essa janela mantém o Cítrica na bandeja; o ícone pode estar no menu de ícones ocultos. Clique duas vezes nele para reabrir a janela; use **Sair** para encerrar o aplicativo.

## Compatibilidade

- **Windows 10 versão 1809 ou mais recente, ou Windows 11.** O Qt 6.12 não funciona em versões anteriores, e o instalador recusa a instalação nelas.
- **Visual C++ Redistributable não é necessário.** O Cítrica usa o runtime C++ que acompanha o Qt, tanto no pacote quanto na instalação por `pip`.
- **Windows 11 ARM64:** o instalador e o portátil x64 rodam pela emulação do Windows. Com Python ARM64, `pip install .` usa o OpenCV 5, que não inclui o modelo de rostos, e um Pillow sem AVIF. **Ocultar rostos** e a saída AVIF não aparecem nesse caso.
- **Python 3.12, 3.13 ou 3.14 de 64 bits** para executar pelo código-fonte. O Qt não publica pacotes para Python de 32 bits.

Se algum pacote não carregar, `citrica --doctor` (ou `citrica-cli.exe --doctor`) e **Salvar diagnóstico para suporte** listam cada um com a versão ou o motivo da falha.

## Usar a roda

1. No Explorer, comece a arrastar uma imagem e continue segurando o botão do mouse.
2. Pressione **Shift**. A roda aparece perto do ponteiro.
3. Continue o movimento até o setor **JPG**, por exemplo, e solte o mouse.
4. Confira a cópia ao lado do arquivo original. O original deve continuar intacto.
5. Clique na área de trabalho e abra novamente com **Ctrl+Alt+C**. A roda deve estar vazia.

Para juntar várias imagens em um PDF, selecione-as no Explorer, pressione **Ctrl+Alt+C** e escolha **PDF único**. Arrastar a seleção com Shift ou usar **Enviar para → Cítrica** leva à mesma opção. O atalho lê a seleção da janela do Explorer em primeiro plano; arquivos selecionados na área de trabalho precisam ser arrastados ou enviados.

**Alt** durante o arraste abre ferramentas; **Ctrl** abre ações. **Esc** cancela. As abas **Converter**, **Ferramentas** e **Ações** abaixo da roda fazem a mesma troca: passe o arraste sobre elas, clique, ou use as setas para cima e para baixo. Setas para os lados e Enter permitem selecionar/aplicar uma opção. Durante a conversão, um aviso no canto da tela mostra o andamento e permite cancelar; ao terminar, **Mostrar na pasta** abre o Explorer com a cópia selecionada. Sem arquivo, clique no centro da roda para escolher arquivos. O atalho global, a tecla de arraste, a animação e a inicialização com o Windows são configuráveis. Conflitos de atalho são informados ao salvar.

A ativação observa tecla e movimento do botão. A seleção da janela de origem do Explorer antecipa a prévia, inclusive com o mouse parado ao tocar Ctrl/Alt/Shift; a operação só é autorizada quando o Windows/Qt entrega a oferta real de arquivo. Drops durante o carregamento aguardam as opções ficarem prontas. Arrastes de texto, URLs da web ou pastas não são aceitos como arquivos para conversão. As conversões solicitam o efeito de cópia ao Explorer, inclusive quando Shift sugere mover.

## Personalização e edição

Em **Configurações → Personalizar a roda**, escolha Cítrica, Aquarela, Vidro claro, Grafite ou Alto contraste. **Salvar e testar roda** grava as preferências e abre a roda com a aparência selecionada. O atalho, a tecla de arraste e a inicialização continuam na aba Geral.

Alt abre as ferramentas. Os editores usam prévia ampla e painel de ajustes: recorte com seleção e alças, controles visuais de imagem, PDF paginado/reordenável e player de áudio/vídeo com linha do tempo. Arraste as alças amarelas ou use Início/Duração/Fim. **Salvar cópia** preserva o original e **Abrir resultado** abre a exportação.

Soltar o arquivo fora de uma opção fecha a roda e limpa a seleção. Ao soltar numa opção válida durante o carregamento, o Cítrica aguarda a análise e conclui a operação. A escolha Mais permite clicar nas opções seguintes após terminar o arraste.

## Motores e ferramentas

O Cítrica 0.7.0 inclui Python, Qt, Pillow/codecs de imagem, PDF, QR, detecção local de rostos e os motores FFmpeg/FFprobe, LibreOffice e Tesseract com modelo OCR. Não é preciso instalar Word, configurar PATH nem baixar motores ao usar a roda. As versões 0.4.0/0.5.0 exigiam motores externos para parte desses recursos.

- **Áudio/vídeo:** conversões e ferramentas usam o FFmpeg/FFprobe da própria pasta instalada, inclusive **Tamanho alvo**.
- **DOCX e PDF:** PDF→DOCX, DOCX→PDF/TXT e TXT→PDF/DOCX funcionam com os motores incluídos, sem Word/LibreOffice. O modo básico pode alterar layouts avançados; PDFs escaneados continuam como imagens no DOCX, sem OCR automático.
- **Outros documentos Office:** o motor LibreOffice incluído atende DOC/DOCX/ODT/RTF/TXT, XLS/XLSX/ODS/CSV/TSV e PPT/PPTX/ODP. Ele roda sem janela, com perfil temporário separado, sem registrar associações de arquivo ou instalar outro aplicativo no menu.
- **Ocultar texto:** Tesseract e o modelo `eng` acompanham o pacote; a detecção acontece localmente. Revise as áreas detectadas, especialmente em texto pequeno ou baixo contraste.
- **Compartilhar:** LocalSend é opcional; AirDrop não está disponível.

Imagens animadas/multipágina e os formatos não listados no README continuam fora do escopo. As receitas, pins de origem, fontes correspondentes e a distinção entre pacote provisório e pacote de publicação estão em [Motores Windows](WINDOWS-ENGINES.md).

## Roteiro para a validação do amigo

Use cópias de arquivos de teste numa pasta com espaços e acentos no nome. Registre a versão do Windows, resolução/escala e qualquer comportamento diferente do esperado.

- [ ] Instalar, abrir a janela e as configurações e confirmar o ícone na bandeja.
- [ ] Soltar e colar arquivos na janela, converter, cancelar uma conversão longa e usar **Mostrar na pasta**. Repetir com o Windows no modo escuro.
- [ ] Durante um arraste com Shift, passar sobre a aba Ferramentas e soltar em Recortar. Conferir o aviso de andamento numa conversão feita pela roda.
- [ ] Arrastar um PNG real do Explorer, tocar Shift, escolher JPG e soltar. Conferir dimensões da cópia e original presente.
- [ ] Sem instalar Office, FFmpeg ou Tesseract no sistema, conferir as opções de DOCX/ODT, XLSX/CSV, PPTX, vídeo e áudio. Converter um PDF com texto para DOCX e editar o texto no Word/LibreOffice.
- [ ] Tocar Ctrl com o mouse parado durante o arraste: a roda de ações deve carregar. Repetir com Alt e Shift.
- [ ] Repetir com vários arquivos selecionados e com um arquivo da área de trabalho.
- [ ] Selecionar três imagens no Explorer, tocar Ctrl+Alt+C e escolher PDF único: um `imagens.pdf` com três páginas, na ordem dos nomes. Repetir com duas abas abertas na mesma janela.
- [ ] Abrir por Ctrl+Alt+C após converter, sem seleção no Explorer: nenhum arquivo, miniatura ou formato antigo deve permanecer.
- [ ] Cancelar com Esc; tentar uma imagem corrompida; reabrir vazia em ambos os casos.
- [ ] Verificar a aparência, abertura, hover e fechamento, inclusive em outro monitor/escala quando disponível.
- [ ] Alt → Recortar, salvar uma cópia e conferir a área. Ctrl → Copiar caminho; conferir ao colar no Bloco de Notas.
- [ ] Ctrl → Copiar; colar no Explorer em outra pasta. Conferir Terminal, Mover e Prateleira com arquivos de teste.
- [ ] Salvar outro atalho global, acioná-lo fora do Cítrica e depois restaurar Ctrl+Alt+C.
- [ ] Fechar configurações e confirmar que a roda continua funcionando. Encerrar pela bandeja e confirmar que o atalho foi liberado.
- [ ] Validar vídeo/áudio, Office, Tamanho alvo e ocultação de texto na VM limpa. Revisar as regiões detectadas antes de compartilhar.
- [ ] Atualizar/reinstalar, desinstalar e confirmar a remoção de atalhos/inicialização automática.

Em caso de erro, use **Configurações → Salvar diagnóstico para suporte**, informe os passos e envie uma captura/gravação. No EXE/portátil, os logs ficam em `%LOCALAPPDATA%/Citrica/Logs/citrica.log` e as preferências em `%APPDATA%/Citrica/settings.json`. O MSIX usa `LocalCache` para logs e `LocalState` para preferências dentro dos dados do pacote; prefira o diagnóstico exportado pelo aplicativo.

CLI e diagnóstico no PowerShell para o instalador EXE ou ZIP portátil, dentro da respectiva pasta:

```powershell
.\citrica-cli.exe --version
# No Windows PowerShell 5.1, preserve o UTF-8 recebido da CLI antes de usar pipe:
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
.\citrica-cli.exe --doctor | Out-File -Encoding utf8 citrica-diagnostico.json
.\citrica-cli.exe "C:\Teste com acentos\imagem.png" --to jpg
```

## O que foi validado e o que ainda falta

A [validação 0.7.0](VALIDACAO-0.7.0.md) registra o CI do pacote final: 304 conversões sobre 50 extensões, 23 operações de mídia, 38 operações estáticas, ciclo do instalador e Explorer em 100%/150%. A VM Windows 11 testou o mesmo executável nos novos editores e em 12 percursos reais do Explorer, incluindo a soltura fora da roda. A variante MSIX QA instalada confirmou os cinco estilos e a persistência, com escala Qt efetiva 1,0/1,5. Isso não equivale a validar todos os PCs, monitores ou documentos do usuário, nem à certificação da Store.

O teste anterior de instalação em VM limpa, atualização desde a versão pública 0.5.0, remoção e 24 arrastes pertence à candidata 0.6.0 e permanece em [VALIDACAO-0.6.0.md](VALIDACAO-0.6.0.md). As evidências históricas não substituem os resultados desta atualização.

Para forçar o motor incluído mesmo com LibreOffice instalado, defina `CITRICA_OFFICE_ENGINE=builtin` antes de iniciar o aplicativo ou a CLI. O padrão automático prefere LibreOffice quando encontrado.
