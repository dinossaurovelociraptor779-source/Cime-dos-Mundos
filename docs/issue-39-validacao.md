# Cime dos Mundos 5.0 — acompanhamento da issue 39

## Alterações nesta branch

- Notas visuais usam a parte inteira da nota, com representação para zero e 10 reservado a 10,0.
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
