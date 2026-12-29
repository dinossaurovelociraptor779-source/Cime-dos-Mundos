# Transferência do Neon no Cime 5.0

## Comportamento atual

O armazenamento mantém um snapshot ZIP do diretório de dados no Neon. Cada instância consulta primeiro a versão. Uma instância aquecida reutiliza os arquivos locais enquanto a versão não muda. Uma gravação que altera arquivos ainda envia o ZIP completo. A mudança desta branch mantém esse formato e o banco existente.

Os registros `cime_persistence` nos logs mostram contagens e bytes do payload baixado e enviado, a confirmação da gravação, o tempo de compactação e o tempo da operação. Os valores excluem a sobrecarga do protocolo e podem diferir da cobrança do Neon. A transferência total depende também de consultas e respostas do protocolo. Use as métricas do painel Neon para conferir a cobrança.

## Durante a indisponibilidade

A última cópia completa fica no dispositivo, separada por conta. O IndexedDB permite guardar bibliotecas maiores. A cópia antiga é preservada se o armazenamento local falhar. Sem cópia local, a interface informa a limitação. Uma resposta incompleta não substitui uma biblioteca completa.

A interface bloqueia alterações após uma falha de banco confirmada e verifica a recuperação com intervalos crescentes. O servidor também devolve falha quando não consegue persistir uma alteração. Consultas POST de catálogo e análise visual são tratadas separadamente de gravações. Elas ainda podem falhar se a rota depender do banco.

Os intervalos de tentativa do backend valem por instância. Uma nova instância pode fazer uma tentativa própria. A recuperação depende de uma resposta completa da biblioteca.

## Avaliação da persistência incremental

A maior redução potencial viria de gravar apenas os registros alterados. Uma migração exigiria identificar títulos e temporadas por IDs estáveis, registrar operações com identificadores únicos e controlar versões por registro. Em conflitos, a gravação deve comparar a versão esperada e devolver o conflito para resolução. Uma transação deve registrar a alteração e seu identificador juntos para permitir repetição sem duplicação.

Antes de qualquer migração, testar em uma cópia isolada a equivalência de títulos, notas, temporadas, progresso, favoritos, datas, observações e capas. Simular interrupção e repetição de operações, gravações concorrentes e restauração. Preservar o snapshot original e documentar a volta ao formato anterior. Nenhuma migração foi executada nesta branch.

## Verificação

Os testes automatizados usam conexões simuladas e armazenamento temporário. Eles não acessam o Neon real. Os testes de navegador em dispositivos reais e de persistência no Neon continuam pendentes até existir um ambiente de teste autorizado e disponível.

Na implantação anterior da branch de interface, a Vercel informou `Resource provisioning failed`. A consulta aos eventos de build não retornou eventos. A causa específica e a configuração do ambiente não puderam ser confirmadas pelos eventos disponíveis. A validação de preview continua pendente.
