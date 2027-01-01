# Cime dos Mundos 5.0 — acompanhamento da issue 39

## Alterações nesta branch

- As estrelas são vetoriais e exibem uma única nota legível. A parte inteira define a faixa, com estrela zero para 0,0–0,9 e estrela 10 somente para 10,0. Não há alteração dos registros pessoais.
- A coleção de estrelas inclui uma conferência somente leitura dos títulos cuja faixa visual anterior diferia da correta ou cuja nota é inválida. Ela usa os títulos disponíveis na biblioteca carregada.
- Filtros de gênero exibem apenas nomes.
- Capas enviadas pelo usuário têm prévia com zoom e posição. O enquadramento é convertido em uma imagem 2:3 antes do envio.
- O importador Tomato aceita PDFs com texto selecionável e mostra uma prévia. A leitura usa PDF.js 4.10.38 carregado sob demanda de jsDelivr. PDFs digitalizados precisam de OCR.
- A biblioteca evita substituir os dados já exibidos quando a contagem recebida indica resposta incompleta. O carregamento de mais cartões pode acrescentar elementos sem reconstruir os anteriores.

## Verificação

Execute `node --test tests/cime_ui.test.cjs` para verificar as faixas, exemplos sintéticos de linhas de PDF e a sintaxe dos scripts. Os testes sintéticos e a compilação dos scripts foram verificados durante a implementação.

Ainda é necessário testar no navegador com um PDF real do Tomato, os formatos anteriores, capas em diferentes proporções e dispositivos móveis e desktop. A extração de PDFs depende do layout do documento e da disponibilidade do CDN.

## Pendências

- Comparar notas históricas com as estrelas exibidas, sem alterar registros em massa.
- Medir desempenho e fluidez em dispositivos reais.
- Validar carregamento e contagem da biblioteca com dados reais.
- Avaliar o Smart Vision após a descrição detalhada do problema.
- Medir tamanho e transferências do snapshot no Neon e avaliar persistência incremental com testes de integridade. O código existente já consulta a versão antes de baixar o snapshot e evita salvar quando a assinatura local não mudou.
- Validar as rotas e a persistência quando o serviço estiver disponível.

Nenhum banco foi acessado ou alterado durante estes testes. A publicação em produção permanece pendente de validação.

## Reconhecimento visual e desempenho

- Capturas de cenas consultam trace.moe e a visão em paralelo quando há um provedor visual disponível. O OCR só encerra a primeira etapa quando encontra uma linha que corresponde a um alias conhecido.
- A análise profunda inclui recortes do centro, topo e base. A busca visual na web é opcional e requer `GOOGLE_CLOUD_VISION_API_KEY` configurada. O serviço recebe a imagem quando a identificação permanece incerta e pode gerar cobrança conforme o plano contratado.
- A busca web só promove correspondências integrais de páginas de catálogos com título confirmado. A ausência de correspondência mantém a identificação em aberto.
- Caches de OCR, visão e pesquisa de catálogo passaram a ser temporários por instância. Isso evita gravar esses caches no SQLite e enviar o snapshot por causa dessas operações.
- O modo “Uma obra” evita o OCR adicional do navegador quando o servidor já confirmou a identificação. O modo de catálogo continua disponível.

## Testes automatizados

O [workflow da branch](https://github.com/dinossaurovelociraptor779-source/Cime-dos-Mundos/actions/runs/51139948598) concluiu a compilação Python e os testes Python e JavaScript com sucesso. As chamadas externas dos testes de busca visual são simuladas.

Faltam testes com fotos reais de animes, séries e pôsteres, medição de latência e validação da biblioteca e do salvamento na prévia. A precisão depende da imagem, dos catálogos e dos provedores disponíveis. Nenhuma identificação é garantida.

Não houve acesso ao Neon nem publicação manual em produção.

## Conferência das sete pendências

1. Estrelas vetoriais e faixas decimais cobertas por testes de 0,0 a 10,0. Notas históricas não foram alteradas. A comparação com os registros reais continua pendente.
2. Filtro de gêneros mostra apenas nomes, incluindo a opção de todos os gêneros.
3. Importador aceita PDF com texto e mantém os formatos anteriores. PDFs digitalizados e layouts reais ainda precisam de validação.
4. Capas manuais oferecem prévia, zoom e posição em proporção 2:3. Conferir com imagens reais de proporções diferentes.
5. Biblioteca conserva a última cópia completa e sinaliza indisponibilidade. A recuperação com Neon real continua pendente.
6. Identificação aceita seleção de até seis áreas e busca títulos em listas. Precisão com fotos reais depende dos catálogos e provedores.
7. Capas fora da área visível usam carregamento sob demanda e a grade acrescenta cartões. A fluidez em celulares e PCs reais ainda precisa ser medida.

O teste de integração em PostgreSQL temporário usa dados fictícios. O preview da Vercel e o Neon real precisam de validação antes da publicação.

