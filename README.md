# Cortes Studio · 0.12.3 (Central TikTok · homologação)


## Homologação segura 0.12.3 — comece aqui

1. Baixe o ZIP da branch `central-tiktok-buffer` e extraia **em uma pasta nova**, nunca sobre a instalação estável. Feche a janela do Studio antigo para liberar a porta 8765.
2. Abra **HOMOLOGAR.bat**. Se a pasta nova não tiver `.venv`, selecione a pasta do Studio antigo (onde ficam `app.py` e `.venv`). O launcher usa o Python já instalado, sem copiar o ambiente, instalar dependências, substituir o Studio ou migrar seus dados.
O piloto 0.12.2 verifica o canal de homologação automaticamente ao abrir HOMOLOGAR.bat e memoriza a pasta do ambiente Python. Só instala versões mais novas com todos os arquivos permitidos e hashes SHA-256 conferidos, referenciados por commit fixo. Interrupções recuperam o código anterior antes de iniciar. Configuração, credenciais e dados não são substituídos. Sem internet, mantém a versão local. A versão estável não participa desse canal.

3. A Central TikTok abre em modo de homologação. Cole a chave Buffer exclusivamente no campo de senha local, e escolha a organização (se houver só uma, ela é selecionada). As três contas conectadas serão listadas.
4. Selecione o canal TikTok exato de cada perfil; se quiser, informe os nomes das marcas e as contagens de seguidores observadas. Clique **Vincular e homologar os três**. O vínculo é atômico, as contas permanecem pausadas e a leitura verifica conexão, bloqueio, fila e permissão de agendamento informada pelo Buffer.
5. **Conferir conexões (sem enviar vídeo)** repete somente a consulta; ao reabrir o piloto com os três destinos vinculados e a chave disponível, essa consulta ocorre automaticamente. O resultado não comprova os escopos de escrita, upload real, aceitação do conteúdo ou elegibilidade de comércio. Não há worker ativo; apenas o teste privado explícito abaixo permite upload e criação de rascunho. Não abra `INICIAR.bat` para iniciar a produção até revisar a mídia e o destino.
6. Feche o piloto para voltar à versão antiga: basta abrir o `INICIAR.bat` antigo. O manifest estável mantém 0.11.1; não foi publicado um update automático incompatível.

**Teste privado 0.12.3:** com os três canais pausados e vinculados, prepare um vídeo sintético marcado “NAO PUBLICAR” no painel. Confira a prévia e o destino de Achadinhos, autorize o rascunho e confira seu status no Buffer. A tentativa é única, sem agendamento, sem conteúdo real e sem reenvio automático.

O código também verifica MP4 com FFprobe antes de enfileirar e, sobre uma cópia de bytes conferida por hash, antes do envio. O agendamento futuro exige permissão informada no canal. Um teste real posterior continuará exigindo revisão explícita da mídia, direitos, conta, legenda e horário. A marcação de produtos Shop não está implementada na integração Buffer.

---

## Piloto 0.12.0 — Central TikTok e Buffer

**Este branch é de homologação; não é uma atualização automática do canal estável.** O manifest estável permanece 0.11.1. Instale a cópia de teste em uma pasta separada (não sobrescreva a instalação em uso); use `INSTALAR.bat` se faltar o ambiente e `INICIAR.bat`. Para usar cortes existentes no piloto, feche o Studio anterior e faça uma cópia de segurança das pastas de dados/saída/entrada e da configuração, sem compartilhar credenciais. Não abra duas instâncias na porta 8765. Não migre dados de produção sem backup.

- Central TikTok: Masculino, Feminino e Achadinhos, alvo de 1.000 seguidores por conta, quatro publicações diárias iniciais, limite configurável de 4–6, destino exclusivo e pausa individual. O número de seguidores é uma observação manual, não uma medição automática.
- Buffer: crie conta e conecte os três perfis; Settings → API, gere chave com permissão de leitura de organização/canais/posts, escrita de posts e leitura/escrita de assets. No menu Central TikTok cole no campo de senha (DPAPI no Windows; sessão somente em outros sistemas), verifique organizações, escolha a organização, carregue canais e vincule cada perfil. Nunca cole a chave em mensagens ou arquivos versionados.
- A publicação exige MP4 aprovado no Studio, destino, horário futuro, confirmação explícita dos direitos de uso e da revisão, e declaração IA/publicidade quando aplicável. O worker só envia se o perfil e a automação estiverem ativos. Agendado significa que o Buffer aceitou o pedido; a consulta de status remoto ocorre sob demanda.
- A fila impede o mesmo arquivo (SHA-256) de entrar duas vezes, inclusive entre perfis, e evita conflito com a distribuição TikTok original. Limites locais de até 10 pendentes por canal e 4–6 por dia; não enxerga outros agendamentos feitos fora do Studio. O hash não detecta versões visualmente parecidas. Erros ou resultados ambíguos exigem conferência manual no Buffer. A fila não oferece repetição automática; cancelamentos preservam o histórico. Pausar o programa não cancela publicações já agendadas na nuvem.
- Radar de nichos: consulta metadados de vídeos pela API YouTube Data v3 com a chave do Radar existente; cache de 30 minutos para pesquisas manuais, e consulta diária a partir das 07:00 no horário de Brasília se ativada e com o computador ligado. Não faz scraping, download de referências, publicação automática de mídia alheia ou pesquisa global de trends TikTok. Os links externos são referências manuais.
- Primeiro teste real: um vídeo original por perfil, no horário futuro, mantendo a produção anterior intacta. Nenhuma conta real foi usada nos testes nesta etapa. A marcação de produtos Shop, elegibilidade, música nativa e efeitos continuam a requerer verificação/finalização apropriada na plataforma.

[Playbook operacional completo](docs/OPERACAO_TIKTOK.md).

---

## Atualização 0.11.1 — conexões e radar

- **Contas conectadas:** OAuth Desktop oficial do TikTok, com state de uso único, PKCE (SHA-256 hexadecimal, conforme a documentação do TikTok), escopos consentidos, troca de código e rotação de refresh token. Não usa credenciais do navegador do usuário. Registre exatamente `http://127.0.0.1:8765/oauth/tiktok` no Login Kit Desktop. No Sandbox, adicione a conta de teste e use as credenciais correspondentes. Marque métricas e/ou rascunhos apenas se os escopos estiverem habilitados no app.
- **TikTok:** a integração envia rascunhos aprovados para finalização na própria rede, não publica publicamente de forma autônoma. Sandbox, análise do aplicativo e políticas da plataforma podem limitar a publicação. Consulte [Login Kit Desktop](https://developers.tiktok.com/docs/en/login-kit-desktop), [Sandbox](https://developers.tiktok.com/docs/en/add-a-sandbox) e [upload de rascunhos](https://developers.tiktok.com/docs/en/content-posting-api-get-started-upload-content).
- **Instagram/Facebook:** campos de Access Token na interface, verificação do perfil e suporte à conta profissional vinculada à Página. A identidade validada não comprova permissão para publicar ou ler métricas. O fluxo Instagram Login por URL ainda requer MP4 em HTTPS público; a alternativa Facebook Login com Página pode enviar arquivos diretamente.
- **Muse:** opção de fluxo manual com exportação do MP4 e legenda; não há envio automático por uma API Muse verificada.
- **Radar:** configuração de chaves na interface; a chave já instalada no Windows permanece compatível. Nova amostra de lives públicas de jogos via YouTube Data API, com classificação por audiência simultânea observada e agrupamento por canal. Consulta de lives separada dos vídeos populares, limitada a uma por hora para conservar a cota. Resultados parciais e falhas aparecem por fonte, com horário da tentativa e da última leitura com dados. Os filtros atuam sobre até 50 itens de cada grupo antes do Top 10; país desconhecido não é presumido como Brasil. A interface acompanha consultas manuais sem precisar pressionar Atualizar.
- **Segurança:** tokens e chaves digitados no aplicativo são guardados no Windows por DPAPI em `dados`; nos demais sistemas são somente de sessão. Não são retornados pelos endpoints de estado nem registrados no SQLite. As variáveis de ambiente anteriores continuam aceitas. A desconexão remove o vínculo local; revogue também no portal da plataforma.
- **Estabilidade:** conexões SQLite usadas em blocos de contexto são fechadas após commit/rollback. Nenhum corte, configuração de marca, agendamento ou arquivo de entrada/saída deve ser substituído pelo atualizador.
- **Validação:** testes automatizados de OAuth com respostas simuladas, credenciais, estados, falha parcial e ranking; para publicação real é necessário validar cada conta no Windows. O radar nunca inventa resultados e não oferece acesso global às tendências TikTok/Instagram pelas APIs utilizadas.

---


Estúdio local para Windows com Python 3.11, FFmpeg e FFprobe. O usuário mantém as fontes e os arquivos de saída no computador.

## Primeiro corte

1. Abra INICIAR.bat. Para atualizar uma instalação existente, vá a Configurações avançadas → Verificar atualizações. Aguarde o fim da tarefa e recarregue a página com Ctrl+F5.
2. Selecione o streamer, adicione uma URL pública compatível ou coloque a gravação em entrada. Na biblioteca, escolha a gravação e prepare a prévia.
3. Escolha a modalidade e o formato. Para separar o rosto, carregue um quadro e arraste sobre a webcam. Para usar a sugestão, ative a detecção em Configurações. Essa instalação opcional requer internet e o ambiente .venv do app. Baixa OpenCV 4.11 e o modelo [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet), com verificação SHA-256 do modelo. A imagem é analisada localmente. A região de jogo é uma estimativa geométrica. A detecção usa um quadro fixo e pode errar ou excluir parte da cena. Confira antes de gerar.
4. Em Legendas, formato de exportação e posição da webcam, selecione o estilo, as cores, a quantidade de palavras, a proporção e a qualidade. O modo Preencher tela recorta bordas. Imagem inteira preserva a área escolhida. Para duas pessoas, selecione a primeira em Webcam e a segunda em Jogo. O texto da prévia é ilustrativo. Margens, fontes e quebras podem mudar no MP4. Aumentar a resolução não recupera detalhes.
5. Gere de 1 a 10 cortes. O controle Pausar trabalho age em pontos de parada seguros. Uma etapa sem atualização de progresso pode demorar para interromper. Retomar reaproveita blocos e partes já concluídas, podendo recomeçar a etapa interrompida. Cancelar mantém os cortes finalizados. O processamento pesado da fila é serial.
6. Em Revisar cortes, abra Editar corte. Arraste os controles de início e fim dentro do intervalo existente, ajuste os textos e configure o visual abaixo. Salve uma cópia. O original continua disponível. É preciso manter a fonte acessível. A cópia editada é independente da série. ZIP usa o filtro ativo, limitado a 100 cortes. O SRT é criado nas novas renderizações. Para cortes anteriores, gere uma cópia com as legendas importadas do ASS.
7. A nota é um indicador local baseado em fala, frases completas, mudanças de volume e imagem e dados do chat quando disponíveis. Risadas são inferidas por texto. A busca por blocos termina ao encontrar material suficiente. O resultado não mede viralização nem cobre necessariamente a live inteira. O chat depende do replay público do YouTube. Para Twitch e Kick o app utiliza fala e sinais do vídeo. Não foi verificada API pública de histórico VOD equivalente. Fontes podem ter bloqueios, limites ou exigir autorização.

## Distribuição e monitoramento em 0.11.0

Comece em **Contas conectadas**. Em **Preparar envios**, abra os vídeos, aprove os escolhidos e selecione os destinos. Confira se quer dividir o lote ou repetir cada corte em cada conta. Defina dias e horários de Brasília, revise os textos e confirme a distribuição. Essa confirmação autoriza envio real, inclusive quando a automação está em modo manual. Um lote comporta até 100 cortes e 120 envios, sujeito aos intervalos, às cotas da conta e à rede. O limite local de 30 por dia não garante aceitação pela rede. O TikTok tem teto local de cinco rascunhos por janela de 24 horas.

Acompanhe o **Calendário**. Para mover um agendamento local, arraste para outro dia, confira o horário e salve. Retirar a aprovação cancela envios locais pendentes. Publicações enviadas à rede precisam ser administradas diretamente lá. O estado “conferir” exige conferir a conta antes de qualquer nova ação porque o resultado do envio ficou incerto. Não há repetição automática nesse caso. Após ficar desligado por mais de 15 minutos além do horário, o programa exige novo agendamento. A pausa da produção não suspende a agenda.

**Mantenha o aplicativo aberto e o computador ligado e conectado**, inclusive para coletas e pesquisas. O YouTube pode assumir um envio marcado como nativo. Confira o horário e a visibilidade no Studio antes de desligar o PC. Nenhum serviço em nuvem foi contratado ou ativado. Consulte [pesquisa e infraestrutura](PESQUISA.md).

### Conexões experimentais

As integrações foram testadas com respostas simuladas. Publicação pública depende de permissões, elegibilidade, formato, cotas e análise do aplicativo pelas plataformas. Confira manualmente direitos, identidade visual, proporção, público, duração e demais requisitos. Prefira MP4 vertical. Não há conversão automática por rede. Credenciais devem permanecer no Windows do usuário. As variáveis de ambiente são lidas ao abrir o aplicativo. Para contas adicionais, repita com sufixos _2 até _20 e sincronize. Desconectar remove o vínculo local. Revogue também o acesso nos portais das redes quando necessário.

- **YouTube**. Habilite a Data API, crie um cliente OAuth de computador e salve o arquivo em `dados/google-desktop.json`. Clique em Conectar YouTube a cada canal. A sessão usa PKCE e o cofre local usa DPAPI no Windows. Em outros sistemas os tokens duram somente a sessão. O envio confirmado pede publicação pública ou agendamento nativo. Projetos sem auditoria podem estar restritos a vídeos privados.
- **Instagram e Facebook**. Configure `CORTES_FB_TOKEN` com token de Página com permissões de publicação e leitura. O app procura a conta profissional vinculada e pode enviar o MP4 diretamente. Para Instagram Login com `CORTES_IG_TOKEN`, informe um link HTTPS público do MP4 aprovado, sem parâmetros ou credenciais. A Meta busca o arquivo da URL fornecida. O app não hospeda o vídeo nem comprova a identidade do arquivo remoto.
- **TikTok**. Configure `CORTES_TIKTOK_TOKEN` com user.info.basic e video.upload. Finalize a legenda e poste pela caixa de entrada no TikTok. A leitura de métricas exige video.list e o ID de postagem pública disponibilizado pela plataforma. Não há leitura de comentários individuais do TikTok.
- Use somente tokens oficiais de aplicativos autorizados. A emissão e a renovação de tokens da Meta e TikTok são externas. Em instalações antigas sem requests, atualize as dependências da instalação. Nunca publique credenciais no repositório.

### Estratégia, criação e limites

Em **Automação**, o modo manual consulta os módulos sob demanda. O semiautomático pesquisa e coloca na fila um corte por novo vídeo do YouTube de perfis autorizados em **Streamers**. O avançado pode também gerar continuações para revisão se você ativar a opção em Crescimento. São necessários arquivo de origem, autorização vigente, espaço, limite de produção, trecho livre e indícios de continuidade temática na transcrição em cache. A reserva de espaço é verificada antes de enfileirar, sem garantir espaço suficiente para terminar um trabalho. A busca antiga de canais é independente. Autorize somente conteúdo que possa reutilizar.

O Radar consulta Google Trends Brasil, jogos do YouTube com `CORTES_YOUTUBE_API_KEY`, lives em português da Twitch com `CORTES_TWITCH_CLIENT_ID` e `CORTES_TWITCH_TOKEN`, e Kick com `CORTES_KICK_TOKEN`. Algumas fontes exigem tokens de aplicativo. Os rankings são amostras e os filtros atuam sobre os primeiros dez resultados de cada grupo. A consulta a Instagram e TikTok é manual. A primeira leitura mostra volume. A variação depende de novas leituras. Acesso e disponibilidade podem mudar.

Crescimento acompanha somente publicações vinculadas ao estúdio, até oito por ciclo. Uma leitura indisponível não equivale a zero. O texto de até 100 comentários por consulta, onde permitido, serve para identificar pedidos de continuação com regras locais e contagem por autor pseudonimizado por postagem. A amostra pode omitir comentários e gerar falsos positivos. O relatório resume os sete dias recentes. O painel exibe até 300 publicações monitoradas, 1.500 registros do calendário e 2.000 cortes recentes.

A nota compara visualizações com pelo menos três outros cortes de idade e duração semelhantes na conta. Não prevê viralização. Os horários começam como referências gerais da [Buffer](https://buffer.com/resources/best-time-to-post-social-media/). O programa verifica semanalmente se o estudo foi atualizado quando há programações, com revisão humana para incorporar novos horários. Com pelo menos três posts em cada um de dois horários diferentes, usa a mediana de visualizações coletadas entre 23 e 25 horas de idade nos últimos 90 dias. Os dados disponíveis variam entre contas.

## Referências de produto

O desenho reúne a seleção por sinais de [OpusClip](https://www.opus.pro/clipanything), a revisão de enquadramento do [Klap](https://klap.app/how-it-works), a edição por texto do [Vizard](https://help.vizard.ai/) e [Descript](https://www.descript.com/), preferências de [Riverside](https://riverside.com/magic-clips), estilos de [Captions](https://captions.ai/styles), legendas separadas de [VEED](https://www.veed.io/tools/subtitle-editor/srt-editor) e o fluxo de gravações de jogos do [Eklipse](https://eklipse.gg/). O código e o visual são próprios.

## Testes e recuperação

Execute python -m unittest discover -v. Para a interface, use tests/ui_smoke.py com Playwright e CHROMIUM_PATH configurado. O atualizador substitui apenas app.py, updater.py e templates/index.html. A versão que já está instalada executa a atualização. A partir do atualizador 0.10.0, as próximas instalações também guardam uma cópia da configuração e do SQLite em backups. Falha de cópia restaura os arquivos de programa. Para recuperação manual, feche o programa e recupere os arquivos da pasta de backup da versão desejada. Preserve os dados recentes antes de restaurar um banco mais antigo.


## Histórico anterior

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
