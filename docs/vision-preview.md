# Smart Vision e preview

## Identificação de imagens

O modo automático procura títulos próximos a anos e gêneros para consultar catálogos de várias obras. Listas da Crunchyroll também podem retornar mais de uma obra. O modo Catálogo permite forçar essa leitura. A busca depende de texto legível e de correspondências nos catálogos.

Para imagens com capas sem texto legível, selecione **Selecionar várias áreas**. Arraste sobre cada capa ou use as divisões prontas. Até seis áreas são consultadas em sequência. Confira as sugestões antes de adicionar uma obra. As consultas podem usar os provedores visuais já configurados e exigem conexão.

A rota de identificação não salva a foto no diretório incluído no snapshot. A rota antiga de upload conserva o comportamento anterior. Nenhuma biblioteca existente foi migrada.

## Medição com dados sintéticos

Execute `python tests/vision_transfer_benchmark.py`. O teste compara os bytes de payload ZIP que seriam enviados pelo fluxo antigo e pelo novo. Ele usa arquivos temporários e uma conexão simulada. Não mede a cobrança real do Neon nem a transferência de saída do provedor.

Os testes JavaScript cobrem títulos em linhas e metadados variados, listas sem marca, Crunchyroll e geometria das áreas. O teste Python verifica o comportamento das duas rotas de imagem com a análise posterior simulada.

## Vercel

O projeto informou Fluid Compute ativo. A documentação da Vercel informa que a memória não pode ser definida em `vercel.json` com Fluid Compute. Esta branch remove os campos de memória e preserva os limites de duração. O ajuste é uma tentativa verificável de compatibilidade. A causa de `Resource provisioning failed` ainda depende do resultado do preview e dos eventos da Vercel.

Referência https://vercel.com/docs/functions/configuring-functions/memory

Os testes de persistência usam conexões simuladas. A validação com Neon real depende da disponibilidade do serviço e de um ambiente de teste apropriado. A produção não foi publicada por esta branch.
