# CNC Imports — loja online

Loja de fresas e ferramentas para CNC, tupia e marcenaria. Flask + PostgreSQL, hospedada no Render.

## O que tem

- **Catálogo técnico**: filtros por haste, material a cortar e operação; busca por medida (`6x32`); "Encontre sua fresa" na página inicial; ilustração técnica com cotas quando o produto ainda não tem foto.
- **Carrinho e checkout sem cadastro obrigatório**, com preço por quantidade (a partir de 5 e de 10 unidades).
- **Entrega**: retirada, entrega expressa local calculada pela distância do CEP de origem e envio nacional pelo Melhor Envio (Correios e transportadoras). Sem Melhor Envio, é possível definir um frete nacional fixo.
- **Pagamento por PIX**: automático pelo Mercado Pago (QR code e confirmação por webhook) ou manual pela chave da loja. O desconto do PIX é configurável.
- **Conta do cliente**: pedidos, "repetir pedido", cadastro PF/PJ e recuperação de senha.
- **Painel** (`/admin`): pedidos (status, rastreio, e-mail automático ao cliente), produtos (edição, foto, especificação técnica), importação e exportação de planilha e configurações da loja.

## Rodar localmente

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux/Mac: source .venv/bin/activate)
pip install -r requirements-dev.txt
copy .env.example .env          # e ajuste os valores
flask --app wsgi importar produtos.xlsx
flask --app wsgi criar-admin seu-email@exemplo.com
flask --app wsgi run
```

Testes: `pytest`

## Produtos e planilha

No painel, em **Produtos › Exportar planilha**, você baixa todos os produtos com as colunas técnicas (a aba "Como preencher" explica cada uma). Edite no Excel e importe de volta: os produtos são encontrados pelo SKU (ou pelo nome) e atualizados.

A planilha antiga (`categoria, unidade, nome, preco, promocao, imagem`) também é aceita. Nesse caso, medidas, categoria e materiais são **deduzidos do nome** do produto: revise-os no painel (filtro "Sem especificação"). As fotos antigas não são importadas.

## Publicar no Render

1. No Render: **New › Blueprint** e escolha este repositório. O `render.yaml` cria o site, o PostgreSQL, um Key Value (Redis) para o limite de requisições e um disco para as fotos.
2. Preencha as variáveis marcadas como "sync: false" (veja `.env.example`). `SITE_URL` é o endereço público, ex.: `https://www.cncimports.com.br`.
3. Depois do primeiro deploy, abra o **Shell** do serviço e rode:
   ```bash
   flask --app wsgi importar produtos.xlsx
   flask --app wsgi criar-admin seu-email@exemplo.com
   ```
   Sem Shell (plano grátis) isso não é preciso: ao iniciar, a loja importa o `produtos.xlsx` se o catálogo estiver vazio e cria o administrador definido em `ADMIN_EMAIL` e `ADMIN_SENHA` (a senha só é usada na criação; depois de entrar, apague `ADMIN_SENHA`). Para desligar, defina `AUTO_PREPARAR=false`.
4. Entre em `/admin/configuracoes` e preencha WhatsApp, chave PIX, CNPJ e regras de frete.

### Mercado Pago

Crie uma aplicação em <https://www.mercadopago.com.br/developers>, copie o **Access Token de produção** para `MERCADO_PAGO_ACCESS_TOKEN`. Em **Webhooks**, cadastre `SITE_URL/webhooks/mercadopago` com o evento "Pagamentos" e copie a assinatura secreta para `MERCADO_PAGO_WEBHOOK_SECRET`. O valor de cada pagamento é conferido na API antes de o pedido ser marcado como pago.

### Melhor Envio

Gere um token em **Melhor Envio › Integrações › Permissões de acesso** (escopo `shipping-calculate`) e coloque em `MELHOR_ENVIO_TOKEN`; `MELHOR_ENVIO_CONTATO` é o e-mail técnico exigido pela API. Ajuste o tamanho da embalagem padrão e o peso de cada produto no painel.

### Fotos (Cloudflare R2 ou outro S3)

Sem disco permanente (plano grátis do Render), as fotos enviadas ao servidor somem a cada deploy. Use um bucket compatível com S3:

1. **Cloudflare R2** (10 GB grátis, sem custo de saída): crie um bucket, ative **Settings › Public Development URL** (ou ligue um domínio seu) e crie um token em **Manage API tokens** com permissão *Object Read & Write* só nesse bucket.
2. No Render, preencha `S3_BUCKET`, `S3_ENDPOINT` (`https://<id-da-conta>.r2.cloudflarestorage.com`), `S3_REGION=auto`, `S3_ACCESS_KEY`, `S3_SECRET_KEY` e `S3_PUBLIC_URL` (o endereço público, ex.: `https://pub-xxxx.r2.dev`).
3. Em **/admin/configuracoes** aparece se o armazenamento externo está ativo.

Fotos enviadas antes de configurar o bucket ficam no disco local e não são migradas.

### E-mail

Qualquer SMTP serve. Sem SMTP configurado, os e-mails aparecem só no log, e a loja funciona normalmente.
