# Cortes Studio 0.5.0

## Atualizar a instalação existente
1. Feche a janela preta do Cortes Studio.
2. Coloque ATUALIZAR-CORTES-050.py na pasta cortes_studio, ao lado de app.py.
3. Abra o atualizador com Python. Ele cria backup do código e preserva config.json, dados, entrada e saida.
4. Abra INICIAR.bat e atualize a página do navegador (Ctrl+F5).

## Usar
1. Adicione o link individual de uma gravação pública ou um MP4 à pasta entrada.
2. Escolha a gravação no seletor. Adicionar uma fonte não inicia automaticamente cortes.
3. Use Baixar / preparar prévia. Aguarde a fonte ficar aguardando.
4. Escolha um dos cinco formatos e informe seu @, opcional. Salvar meu @ preserva a preferência.
5. Em Ajustar webcam e jogo, carregue um quadro, escolha Webcam e arraste um retângulo. Faça o mesmo para a área do jogo, se necessário. O recorte é fixo; não há rastreamento de rosto.
6. Escolha 3 momentos independentes ou sequência em 3 partes. Na sequência informe o segundo inicial e duração aproximada por parte.
7. Gere o lote. A primeira transcrição pode demorar e baixa o modelo de voz. Cada lote solicita três cortes; se faltar material o app informa. Uma falha durante renderização pode deixar lote parcial, com erro registrado.
8. Aprove ou rejeite. Rejeitados somem da avaliação, ficam no histórico e podem ser restaurados. Gerar 3 novos cortes evita intervalos já usados no modo independente.
9. Em cada corte, abra Legenda de postagem + #, escolha TikTok, Instagram ou YouTube, informe um tema opcional e gere. Edite e copie o texto.

## Formatos
- Fundo desfocado: preserva a imagem original centralizada.
- Webcam 50 / jogo 50.
- Webcam 30 / jogo 70.
- Webcam no canto sobre o jogo.
- Conteúdo em tela cheia.
Todos exportam MP4 vertical 720x1280, 30fps e áudio AAC. Os formatos com preenchimento podem cortar as laterais: revise a área selecionada antes do lote.

O @ do streamer não é mais inserido automaticamente nos novos vídeos. Seu @ fica na marca-d'água e o crédito original fica no texto da postagem. Cortes antigos não são reeditados por esta atualização.

## Atualizações automáticas
O arquivo updates.json aponta para Ferreira-hub01/cortes no GitHub. O canal de versões deste repositório distribui os arquivos listados em manifest.json. Falhas temporárias de conexão não impedem o uso local.
Após publicação, o programa consulta o canal a cada 30 minutos entre trabalhos. Baixa somente os três arquivos de código permitidos, confere SHA-256 e sintaxe Python, cria backup e reinicia. Também pode verificar manualmente e reabrir INICIAR para aplicar. Seus vídeos/configurações não são incluídos no repositório.
Isto não dá acesso remoto ao seu computador: as mudanças precisam ser publicadas no canal para o app recebê-las. Não mantenha outro app aberto na mesma porta 8765 durante a instalação. Não edite manualmente os arquivos de código se quiser receber as versões publicadas: serão substituídos.

## Limitações
Não baixa qualquer plataforma garantidamente. Usa extratores específicos do yt-dlp e aceita apenas links HTTPS públicos de vídeos individuais. DRM, vídeos privados, restrições de acesso, transmissões ativas e bloqueios do serviço não são contornados. Monitor de novas fontes somente YouTube; Kick e Twitch via links de gravações compatíveis.
A seleção dos melhores momentos é baseada em transcrição e regras simples, não em análise visual de jogadas. Os textos de postagem são sugestões por modelos locais, não IA generativa ou pesquisa de hashtags em alta. Não há publicação automática conectada. Autorização de uso e qualidade editorial devem ser revisadas antes de postar. Marca-d'água identifica a origem, não impede cópia.

## Desenvolvimento e testes
Python 3.11+, FFmpeg com libass. Dependências: requirements.txt.
Execute: python -m unittest test_pipeline test_features test_updater -v
