# Cortes Studio 0.6.0

Aplicativo local Windows/Python para transformar gravações em cortes verticais. Sem envio automático para redes sociais.

## O que mudou
- Quantidade de 1 a 10, independente da modalidade: momentos independentes ou sequência.
- Gerar continuação em cada corte: retoma exatamente no fim do vídeo e mantém formato, marca e numeração. Se uma série já foi continuada, use a última parte.
- Análise por blocos de até 180 segundos, interrompida quando já há candidatos suficientes. O primeiro lote não precisa esperar a transcrição de toda a live.
- Modo rápido (Whisper base, beam 1) ou maior precisão (small, beam 5). CPU int8 e até quatro threads. O primeiro uso de cada modelo pode precisar baixá-lo.
- Transcrições em cache, inclusive reaproveitamento da transcrição completa da versão anterior. Continuações analisam apenas a janela solicitada.
- Painel flutuante com progresso real da etapa, contagem de cortes, tempo decorrido e estimativa daquela etapa quando mensurável. Download por faixa, transcrição por bloco e edição por corte têm percentuais próprios; não há estimativa falsa para a live inteira.
- Datas UTC dos registros convertidas para o fuso local do navegador.
- Marca personalizada nos quatro cantos ou centro, tamanho, opacidade e margem, com prévia vertical a partir do quadro carregado. O recorte do rosto continua manual e fixo.
- Textos de postagem específicos por corte/rede, três variações locais, título/gancho, postagem e hashtags editáveis/copiáveis. Baseados na transcrição; não são IA generativa nem pesquisa de tendências. Revise antes de publicar.
- Streamers, busca de gravações e configurações avançadas separados. Perfil aplicado ao selecionar. Duração máxima em horas.
- Correção de codificação UTF-8 no atualizador do Windows.

## Como receber a atualização
Com 0.5.0 instalada, o canal é `Ferreira-hub01/cortes`. Use Verificar atualizações ou aguarde a verificação entre trabalhos. A nova interface aparece após o reinício; pressione Ctrl+F5.

### Se o atualizador 0.5.0 mostra erro charmap
O código antigo falha ao ler o próprio app antes de baixar a correção, então pode precisar de uma inicialização com UTF-8 uma única vez. Termine o trabalho atual, feche a janela preta do programa e, na barra de endereço da pasta `cortes_studio` do Explorador, execute:

```bat
cmd /k "set PYTHONUTF8=1&& INICIAR.bat"
```

Isso abre o mesmo programa com UTF-8, permitindo receber a versão corrigida. Não apaga dados nem precisa baixar outro pacote. Espere a atualização/reinício e use Ctrl+F5. Depois volte a usar INICIAR normalmente.

## Fluxo
1. Selecione/cadastre o streamer (aplica às novas fontes), adicione o link de uma gravação ou um vídeo na pasta entrada.
2. Selecione o vídeo desejado. Baixar/preparar prévia apenas prepara a fonte, sem gerar cortes.
3. Escolha o formato, carregue um quadro e delimite webcam/jogo se necessário. Defina seu @ e posição. Salvar minha marca e formato preserva essas preferências.
4. Escolha modalidade, 1–10 vídeos e velocidade. Sequências também pedem início e duração aproximada por parte.
5. Gere, acompanhe o painel e revise. Cortes ficam disponíveis individualmente conforme terminam. Rejeitar move para o histórico, sem apagar o MP4.
6. Em cada corte, escolha Gerar continuação ou Legenda de postagem + #.

Se não houver conteúdo suficiente, o app gera a quantidade disponível e registra a diferença. Uma falha pode deixar lote parcial; os cortes já registrados são preservados. Em cortes antigos sem configuração salva, a continuação usa o formato atual do painel e avisa na interface.

## Limites e desempenho
Os cortes são renderizados um por vez, evitando abrir dez processos pesados simultaneamente. O modo rápido reduz trabalho de transcrição, mas não garante tempo fixo: depende do computador, duração, quantidade de fala e download. Fontes remotas ainda precisam ser baixadas; a otimização por blocos é na análise/transcrição. O algoritmo de seleção usa regras sobre a fala, não análise visual de jogadas. Como para ao encontrar candidatos suficientes, não compara com todos os momentos do restante da live.

MP4 720x1280, 30fps e AAC. Cinco formatos: desfocado, webcam/jogo 50/50 ou 30/70, webcam no canto e conteúdo em tela cheia. Fonte e créditos ficam na postagem; a marca personalizada identifica o corte, não impede cópias.

Links públicos HTTPS com extrator específico do yt-dlp. Não há garantia de funcionamento em qualquer plataforma. Transmissões ativas, DRM, perfis/playlists e restrições de acesso não são contornados. Monitor de novidades apenas YouTube; Kick/Twitch via links individuais compatíveis.

## Dados e atualização
`config.json`, `dados`, `entrada`, `saida` e backups permanecem no computador e não são publicados. Atualização permite apenas app.py, updater.py e templates/index.html, verifica SHA-256/sintaxe, faz backup e instala entre trabalhos. O manifesto referencia os arquivos de um commit fixo. Não concede acesso remoto ao computador.

## Verificação
`python -m unittest discover -v`

Testes cobrem renderização real dos cinco formatos, posições da marca, API de revisão, limites, sequência e continuação, preservação de configuração, cache e parada por blocos (modelo simulado), progresso, migração e integridade do atualizador. Teste de interface em Chromium cobre seleção, prévia, legendas, quantidade, continuação, fuso de Brasília, preservação de edição ao chegar novo corte e largura mobile.

Não foi medido tempo de transcrição no computador do usuário. O código continua exigindo revisão humana de contexto, legenda e enquadramento.
