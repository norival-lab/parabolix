# Parabolix

Calculadora balística compacta em formato **Barra HUD Topo** flutuante para Windows (Python 3.12 + PySide6).  
Totalmente externa e manual: não lê memória, não injeta código e não simula entrada no jogo.

## Recursos

- **Barra HUD ultra-compacta** (`~640 × 56 px`), sempre no topo e translúcida (recolhe para pílula com `—`).
- **18 mobiles** organizados em *Mecânico*, *Biônico* e *Escudo* com constantes editáveis em `data/mobiles.json`.
- **Bússola de vento 360°** interativa com encaixe suave nas 8 direções principais.
- **Popovers sob demanda**:
  - `∠` **Ângulos**: faixa `20°–80°`, `±1°` clicável, sensibilidade e destaque **`Mais seguro`**.
  - `⊞` **Matriz**: tabela `Ângulos × Distâncias (1–16)` clicável (opção de incluir `30°`).
  - `⚙` **Calibração**: perfis por servidor, ajuste fino de gravidade/vento, assistente de sugestão rápida e opacidade.
- **Auto-Leitura do Vento (100% em RAM, zero prints no disco):**
  - **`👁`** liga/desliga a leitura automática contínua (~0,45s, com filtro de estabilidade e respeito a ajustes manuais). Clique direito em `👁` abre a prévia e configuração.
  - **`⚡`** (ou atalho global **`F7`**) força 1 leitura instantânea naquele momento.
  - **`🎯 Selecionar área`** demarca o círculo do vento 1 vez; **`✓ Aprender`** salva os dígitos `0–9` em `data/wind_templates.json` (~3–10 KB, preservado em atualizações).
- **Auto-opacidade**: discreta fora do mouse, acende ao passar por cima.

## Atalhos & Ergonomia

- **`F7`**: lê o vento da área marcada imediatamente.
- **`F8`**: mostra / oculta a barra globalmente.
- **`F9`**: trava / destrava modo *click-through* (cliques atravessam a barra para o jogo).
- **Rodinha do mouse** sobre Distância (`±0.5p`), Ângulo (`±1°`) e Vento (`±1`). Segure **`Shift`** para passos rápidos (`±1.0p`, `±5°`, `±5`).
- **Arraste livre:** clique e arraste por **qualquer área vazia/texto da barra** (ou pelo ícone `⋮⋮`), inclusive com suporte a **múltiplos monitores** e na pílula recolhida · **Duplo-clique em `⋮⋮`** para centralizar no topo.
- **Redimensionamento livre:** arraste pelas **bordas laterais (`↔`)** para esticar/encurtar a largura (a barra `0–4` acompanha) ou pelas **bordas/cantos (`↕` / `⤡`)** para ajustar a escala proporcional (`75%–145%`). Também há slider de escala e botão **Tamanho padrão** em `⚙`.

> Dica: jogos precisam rodar em **modo janela** ou **janela sem bordas** (*borderless*) para que janelas externas fiquem visíveis por cima.

## Rodar em desenvolvimento (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m parabolix
```

Ou dê dois cliques em `parabolix.pyw` (sem abrir janela de console).

## Testes

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## Atualização automática pelo GitHub

A barra possui o botão **`↻`** para verificar e instalar novas versões direto do **GitHub Releases**:

- **No uso diário:** quando houver nova versão publicada, o botão `↻` acende em verde. Clique nele e depois em **⬇ Atualizar agora** — o `Parabolix.exe` baixa o `.zip`, preserva seus perfis personalizados/`settings.json`, substitui os arquivos e reinicia automaticamente.
- **Rodando pelo código-fonte:** se a pasta for um clone Git, o botão executa `git pull --ff-only`.
- **Configurar o repositório:** informe `usuario/repositorio` em `⚙ → Atualização (GitHub)` **ou** já embuta na hora do build:

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1 -GithubRepo "usuario/parabolix"
```

### Fluxo para publicar uma atualização
1. Atualize `__version__` em `parabolix/__init__.py` (ex.: `"1.0.1"`).
2. Rode o `build.ps1 -GithubRepo "usuario/parabolix"`.
3. Crie uma Release no GitHub com a tag `v1.0.1` e anexe `dist\Parabolix-win64.zip`.

## Gerar pacote portátil (`.exe` / `.zip`) para GitHub Releases

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1 -GithubRepo "usuario/parabolix"
```

O pacote pronto será salvo em `dist\Parabolix-win64.zip`. Basta anexá-lo em uma Release no GitHub para que qualquer pessoa baixe, extraia e dê dois cliques em `Parabolix.exe` — sem precisar instalar Python.
