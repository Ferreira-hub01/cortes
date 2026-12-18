# Cortes Studio • referências e decisões de produto

Consulta em 18 de dezembro de 2026. Revisão de páginas públicas e documentação. Não houve contratação de serviços, análise de código de terceiros ou teste de contas comerciais. Os critérios abaixo orientam o desenvolvimento. Consulte o histórico da versão para conferir o que foi entregue.

## Do corte à distribuição

| Referência | Recurso relevante | Decisão de produto |
| --- | --- | --- |
| [OpusClip](https://www.opus.pro/) | Seleção de momentos e reenquadramento | Mostrar o resultado antes de aprovar e permitir corrigir as áreas sugeridas. |
| [Klap](https://klap.app/tools/ai-video-clipping-tool) | Modelos de edição consistentes | Reaproveitar o visual da série nas partes seguintes. |
| [Eklipse](https://eklipse.gg/help/what-are-highlights/) | Destaques de partidas e reações | Preservar o contexto de fala e jogo em torno de picos de atividade. |
| [Vizard](https://help.vizard.ai/en/articles/10441547-how-to-schedule-using-the-calendar) | Programação pelo calendário | Revisar o horário de um corte sem precisar reabri-lo no editor. |
| [Meta Business Suite](https://pt-br.facebook.com/business/learn/lessons/introduction-meta-business-suite) | Rascunhos e planejamento de conteúdo | Distinguir envio, agendamento aceito, processamento e publicação confirmada. |
| [Metricool](https://help.metricool.com/best-time-to-post-on-social-media-in-metricool-w7ll9) | Distribuição da atividade do público por faixa de horário | Informar a base usada para recomendar horários. |
| [Later](https://later.com/blog/best-time-to-post-on-social-media/) | Horários por rede na programação conjunta | Permitir que o mesmo corte saia em horas diferentes. |
| [Hootsuite](https://help.hootsuite.com/s/article/social-strategy-create) | Relatórios de dias e horas | Separar comparações por conta para evitar confundir audiências. |
| [Buffer](https://buffer.com/resources/best-time-to-post-social-media/) | Estudo de 25 de março de 2026 com mais de 52 milhões de postagens | Usar as faixas de referência como hipótese inicial, com confiança limitada. |

O estudo do Buffer cobre diversas redes e nichos. A amostra não representa especificamente os fãs brasileiros de um streamer. Para testar horários, alternar janelas de publicação em dias equivalentes, manter a frequência e comparar vídeos de duração, assunto e idade semelhantes. Verificar quantas observações respaldam o resultado. Um vídeo excepcional pode alterar a média sozinho.

## Crescimento e mercado

| Referência | Recurso relevante | Critério para interpretar os dados |
| --- | --- | --- |
| [YouTube Studio](https://support.google.com/youtube/answer/9314416/) | Atividade da audiência | Distinguir presença do público na rede do resultado dos cortes publicados. |
| [Social Blade](https://socialblade.com/developers) | Histórico e classificações | Usar observações sucessivas para medir velocidade. Dados ausentes permanecem indisponíveis. |
| [vidIQ](https://support.vidiq.com/en/articles/9660010-outliers) | Vídeos acima do desempenho habitual | Comparar o vídeo com a base do próprio canal para reconhecer criadores menores. |
| [TubeBuddy](https://www.tubebuddy.com/tools/youtube-competitor-analysis-tool/) | Acompanhamento de canais e lançamentos | Delimitar o conjunto de canais consultados no ranking. |
| [Google Trends](https://support.google.com/trends/answer/3076011?hl=pt-br) | Pesquisas em alta por região e período | Tratar volume de buscas como interesse por um assunto. Manter separado das visualizações de vídeos. |
| [TikTok Creative Center](https://ads.tiktok.com/help/article/about-the-creative-tips-finder) | Descoberta de temas e exemplos criativos | Oferecer consulta externa quando faltar acesso programático autorizado. |

Uma lista parcial deve indicar origem e período. Uma primeira leitura permite medir volume. Para medir aceleração são necessárias pelo menos duas taxas em intervalos distintos. Pedidos de continuação por autores únicos ajudam a priorizar a revisão da parte seguinte. A aprovação de uma parte não autoriza automaticamente as demais.

## Execução com o computador desligado

A [documentação da Hostinger](https://www.hostinger.com/support/1583765-how-many-cron-jobs-can-you-set-up-in-hostinger/) descreve até duas tarefas cron no plano Single e quantidade ilimitada em Premium ou superior, sujeita a CPU e memória. Os [limites de uso](https://www.hostinger.com/support/1583532-what-to-do-if-your-hosting-plan-limits-are-reached-in-hostinger/) variam com o plano. A consulta à conta exigiu reautenticação. O plano ativo, o espaço livre, as cotas de tráfego, o tempo máximo de execução e os custos adicionais permanecem sem confirmação. Nenhum serviço foi implantado.

Priorizar o agendamento nativo confirmado pela rede. Para uma futura fila remota, conferir a capacidade disponível com os arquivos reais. Por exemplo, 30 cortes hipotéticos de 50 MB exigiriam 1,5 GB antes das cópias temporárias. Usar armazenamento privado com exclusão após o envio, credenciais protegidas, validação de integridade, identificação única por destino e consulta ao estado remoto antes de repetir uma operação de resultado incerto. Uma tarefa cron depende de os vídeos já terem sido transferidos à hospedagem. Para trabalhos locais, manter o programa aberto, o computador ligado e conectado.

## Medição local

A linha de base 0.10.0 em Linux com Python 3.12 executou 43 testes em 13,427 s. A interface passou no teste de navegador Chromium para desktop e celular. Os seis cenários de renderização de 0,6 s com mídia sintética de 480 × 270 levaram de 0,26 a 0,33 s por cenário. Esses valores não estimam uma live real.

Para repetir a medição da prévia, executar `python tests/benchmark_preview.py`. Em um vídeo sintético de três segundos a 1280 × 720 e 30 quadros/s, solicitar o quadro de um segundo seis vezes em cada modalidade. A mediana das cinco repetições após aquecimento caiu de 200,79 ms com decodificação a cada chamada para 0,024 ms com cache em memória. A primeira chamada levou cerca de 224 ms nos dois casos. A medição isola a função de prévia, excluindo rede, busca do arquivo, navegador, transcrição e exportação. O cache mantém até oito entradas e considera caminho, instante e metadados do arquivo.
