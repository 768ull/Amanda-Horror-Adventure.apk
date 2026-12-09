# Amanda Horror Adventure / ATA — versão modificada

## APK ARM64 com cinco fitas e áudio contínuo

**Versão modificada 1.0.1 — compilação automatizada concluída e validada.**

- [Baixar o APK único ARM64](https://github.com/768ull/Amanda-Horror-Adventure.apk/releases/download/ata-5fitas-audio005-3/Amanda-ATA-5-Fitas-Audio-ARM64.apk)
- [Abrir a publicação e as instruções](https://github.com/768ull/Amanda-Horror-Adventure.apk/releases/tag/ata-5fitas-audio005-3)

### Alterações incluídas

- Base ATA com as cinco fitas e níveis 1 a 5.
- Áudio novo audio-005.ogg aplicado ao AudioClip Muzika.
- A fonte de áudio existente foi ligada ao clipe novo, configurada para iniciar com a cena do jogo e repetir em loop.
- Uma única fonte de música foi validada no arquivo Unity, evitando criar uma segunda fonte para a TV.
- Bibliotecas nativas ARM64 incorporadas no mesmo APK; não é necessário instalar arquivos split nem usar o SAI.

### Instalação

1. Baixe Amanda-ATA-5-Fitas-Audio-ARM64.apk.
2. Abra o aplicativo Arquivos do Android e entre em Downloads.
3. Toque no APK e conclua a instalação pelo Instalador de pacotes do Android.

O pacote é com.ingamedev.alisaadventure, versão 1.0.1, ARM64. Foi assinado com chave de teste. Para substituir uma instalação com assinatura diferente, o Android pode exigir desinstalar a versão anterior; faça backup do progresso antes.

### Verificações de compilação

- Presença das cinco fitas e cinco níveis confirmada nos assets Unity.
- Áudio Muzika ligado ao AudioSource existente; play-on-awake e loop ativos; uma única fonte de reprodução.
- Assinatura APK v2/v3 válida.
- APK alinhado e íntegro, manifesto sem dependência de split e bibliotecas ARM64 presentes.

A compilação e as verificações estruturais passaram. A execução real em telefone ainda precisa de teste no dispositivo.

## Arquivos originais

- [Ver os arquivos originais enviados](https://github.com/768ull/Amanda-Horror-Adventure.apk/releases/tag/Amanda)
