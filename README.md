# Cortes Studio 0.7.0

Aplicativo local Windows/Python para transformar gravações em cortes verticais. Sem envio automático para redes sociais.

## Novo: picos do chat

Em cortes independentes, escolha **Chat + fala** para priorizar reação da audiência, ou **Somente fala** para pular a busca do histórico. Em Momentos de interesse do chat, Analisar / atualizar chat permite consultar os picos e usá-los como início de uma sequência. A preparação da fonte pode baixar a gravação, se ainda não estiver disponível.

O replay público do YouTube é obtido pelo yt-dlp, quando disponível. Comentários publicados na página não são usados. Twitch, Kick e arquivos locais continuam pela fala; não há um conector de histórico de chat para essas fontes nesta versão. Sem replay ou em caso de restrição/erro, há aviso e o lote continua por transcrição.

A contagem usa janelas de 15 segundos e compara cada janela com a mediana dos dois minutos de cada lado. Mensagens duplicadas são descartadas e cada autor contribui com no máximo duas mensagens por janela para o cálculo. Exige pelo menos cinco mensagens efetivas e três participantes; crescimento mínimo de 1,8 vezes sobre a referência local (piso de uma mensagem). Isso reduz o efeito de spam de uma conta, mas não identifica todos os bots nem determina se a reação é positiva.

Os cortes de pico começam cerca de 25 segundos antes do centro da janela, duram até 45 segundos e não repetem intervalos já usados. Se faltarem picos, o restante vem da análise da fala. Sequências/continuações respeitam o início original e não são deslocadas pelo chat.

O resumo mostra apenas o histórico recebido; replay incompleto ou vídeo reeditado pode afetar cobertura e sincronização. O download de chat tem limite de dois minutos, 100 MB e a análise até 500 mil mensagens. Em caso de limite, não apresenta o arquivo truncado como análise completa: usa a fala. O resumo é reaproveitado; botão Analisar / atualizar força uma nova busca. Falhas ficam em cache por uma hora. A primeira consulta pode aumentar a espera.

O arquivo temporário do chat é removido após análise. Somente contagens agregadas, intervalos e indicadores dos picos são preservados; nomes, textos e identificadores dos participantes não são gravados no resumo.

Validação: parser/seleção e integração testados com históricos sintéticos no formato NDJSON do yt-dlp, incluindo spam, duplicatas, fluxo constante, ausência de replay, cache e continuação. A disponibilidade do replay real de cada live ainda depende do YouTube e deve ser confirmada no app.

## Melhorias da versão 0.6.0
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


### Versão 0.8.0 — enquadramento completo
Todos os formatos preservam as laterais da área escolhida, com ajuste proporcional e preenchimento do espaço restante. “Imagem completa + frase” reserva uma faixa de 180 pixels no topo; a frase personalizada tem até 80 caracteres. Sem texto personalizado, usa um trecho da fala do próprio corte, sem prometer análise semântica ou viralização. A prévia mostra texto ilustrativo até existir a transcrição. Nos formatos de webcam separada, selecione a webcam na imagem antes de gerar. A webcam já gravada sobre o jogo não pode ser removida recuperando o conteúdo oculto: selecione uma área que a exclua se desejar, ciente de que essa área será recortada. Cortes antigos continuam preservados; gere novos para aplicar o ajuste.


### Versão 0.9.0 — revisão de geração e histórico
- Enquadramento da webcam e do jogo salvo por gravação; ajuda abre a imagem ao precisar selecionar a webcam.
- Linha do tempo com intervalos utilizados, início de busca manual e percentual da duração já convertido em cortes. O cálculo une sobreposições e inclui rejeitados e URLs equivalentes do YouTube. Duração desconhecida pede preparar a fonte.
- Independentes e sequências evitam reutilizar intervalos; repetir exige marcar explicitamente a opção do lote. Busca independente respeita o ponto escolhido.
- Player com suporte a HTTP Range e HEAD para avançar e voltar.
- Chat + fala ajusta os limites a segmentos de fala próximos do pico, sem invadir cortes usados. Aviso visível quando não há replay. Replay automático continua restrito ao YouTube, sujeito à disponibilidade, limite de tempo e acesso da plataforma.
- Excluir live retira da lista ativa, mantém o histórico e os cortes e permite restaurar. Exclusão opcional remove somente originais baixados em dados/<id>/origem.*, nunca arquivos de entrada nem MP4s dos cortes. Gravações em fila ou processamento não podem ser excluídas.


### Versão 0.9.1 — arquivos de chat bloqueados no Windows
A limpeza de temporários não invalida mais uma análise concluída nem oculta um erro anterior de download. O processo é aguardado antes da leitura/limpeza, bloqueios transitórios de leitura são repetidos e limpezas pendentes são retomadas pelo trabalhador. Resultados de erro antigos com WinError 32/33 não ficam presos ao cache de uma hora. Regressões reproduzidas com PermissionError simulado; não substitui validação no computador Windows afetado.


### Versão 0.9.2 — prévia da webcam e seleção da fonte
Arquivos origem.f*.webm/mp4 podem ser faixas separadas. A prévia agora verifica as streams, ignora arquivos somente de áudio e prioriza origem.mp4/mkv/webm final. A produção exige vídeo e áudio no mesmo arquivo; caso só existam faixas separadas, retoma a preparação. Extração de imagem mapeia explicitamente vídeo, informa tempo fora da duração e registra detalhes do FFmpeg na atividade. Testes com arquivos reais de áudio, vídeo e multiplexados.
