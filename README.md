# Liberação para inauguração (Streamlit)

App que lê a avaliação de acompanhamento de inauguração e o relatório "Projeto de Implantação" (PDFs exportados do Sults), mostra o resultado e as pendências e gera um PDF por unidade.

## Rodar
```
pip install -r requirements.txt
streamlit run app.py
```

## Envio automático do PDF ao SharePoint

Destino: site **PREOP** › Documentos Compartilhados › **Aprovações unidades**
(drive `b!bLuNZ_eYxUKq-yoS5kcHSmzbrm-brzlNsRls-VU8LEUmUGC7MuleTLXe8AKYg0_H`, pasta `01XZVRD7VVA6Q2OB4QEFDZL23KPW2ZU6YB`, já fixados no app).

Sem a configuração abaixo, o app funciona igual, mas só oferece o botão **Baixar PDF**.

### O que a TI precisa fazer (uma vez)
1. No portal do Microsoft Entra ID: **Registros de aplicativo › Novo registro** (nome sugerido: `Streamlit Pré-Op Inauguração`).
2. **Permissões de API › Microsoft Graph › Permissões de aplicativo** › `Sites.Selected` › **Conceder consentimento do administrador**.
3. Dar ao app acesso de escrita só ao site PREOP (Graph, com uma conta de administrador):
   ```
   POST https://graph.microsoft.com/v1.0/sites/trigogrupo.sharepoint.com:/sites/PREOP:/permissions
   { "roles": ["write"],
     "grantedToIdentities": [{ "application": { "id": "<client_id>", "displayName": "Streamlit Pré-Op Inauguração" } }] }
   ```
   Alternativa mais ampla (não recomendada): permissão de aplicativo `Files.ReadWrite.All`.
4. **Certificados e segredos › Novo segredo do cliente**. Anotar o valor (aparece uma vez só).
5. Passar ao Pré-Op: ID do diretório (tenant), ID do aplicativo (client) e o valor do segredo.

### Onde colocar as credenciais
No Streamlit Community Cloud: app › **Settings › Secrets**. Em servidor próprio: arquivo `.streamlit/secrets.toml` (nunca no GitHub).
```toml
[sharepoint]
tenant_id = "..."
client_id = "..."
client_secret = "..."
```
Com isso aparecem **Salvar avaliação e enviar PDF ao SharePoint** e, em cada unidade, **Enviar PDF ao SharePoint**. O arquivo se chama `Inauguracao - <unidade> - <aaaa-mm-dd>.pdf` e é substituído se for enviado de novo.
