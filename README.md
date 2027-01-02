<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/logo-light.svg" />
    <img src="docs/assets/logo-light.svg" alt="OriginTheater" width="72" height="72" />
  </picture>
</p>

<h1 align="center">OriginTheater</h1>

<p align="center">
  <strong>English</strong> | <a href="README.zh-CN.md">简体中文</a>
</p>

**A freeform, local-first AI roleplay and narrative system.**

OriginTheater is a personal, local-first AI roleplay and storytelling system. Instead of locking your story into rigid templates or a closed chatbox, worlds, characters, gameplay, and prompts can all evolve freely—and rather than passively waiting for replies, you collaborate with AI to build and shape a living world. Dive in for the thrill of the unknown, or step in at any moment to discuss direction, refine lore, review changes, or roll back and branch from any point so the story stays under control without losing its freedom.

## Core Features

### Freely Evolving Worlds & Characters
> Traditional roleplay tools often revolve around rigid character cards and scattered lorebook entries, leaving little room for rich, living worlds.

OriginTheater breaks free from fixed schemas: characters, locations, factions, events, relationships, and custom rules can be organized however you like and evolve naturally with the story. You can also assign, switch, or clear your active player character at any time—playing from different perspectives or watching the story unfold as an observer.

### Living World State & Round-Scoped Context
> In long-running stories, relying on chat history alone leads to forgotten details and contradictions, while stuffing every note into the prompt quickly dilutes the model's attention.

OriginTheater continuously distills and maintains structured world files as the story progresses, letting the AI inspect and update what it needs on demand instead of dumping unrelated lore into every request. Within a story round, collaboration stays continuous; across rounds, context starts lean and looks back only when needed—balancing long-term coherence with sharp per-turn focus.

### Immersive & Creative Modes
> Hands-off generation can easily drift off course, while constant manual intervention breaks immersion.

Both modes share the same world and history, and you can switch between them at any time:
- **Immersive Mode**: Stay in the story—enter your action or continue directly on the story page, enjoy unexpected turns, and let the world update alongside the narrative.
- **Creative Mode**: Keep the narrative and an editable player-action draft on the left, with a dedicated director thread on the right to brainstorm, update world lore without advancing the plot, or co-write the next round together.

### Unified History for Story, Lore & Discussion
> Rolling back or branching in a typical chat app usually rewinds only the conversation, leaving altered world state behind.

OriginTheater keeps story prose, world lore, and director discussions tightly synchronized on one unified timeline. Whether you roll back to an earlier point, fork a parallel timeline, clean up unused branches, or edit and resend a previous input, the entire world restores together—freeing you to explore alternate paths and see what else might happen.

### Freeform Prompt Tree
> Flat linear prompts are hard to organize modularly, and hand-maintained lore blocks quickly fall out of sync with the current world.

OriginTheater includes a visual tree-based prompt workbench with grouping, nesting, drag-and-drop reordering, and per-node toggles. Prompt entries support dynamic variable references to world content, staying automatically up to date as the world evolves.

## Quick Start

### Requirements

- An OpenAI-compatible model endpoint with **native tool calling (`tools`)** support (such as Ollama, LM Studio, or any compatible cloud API).
- [uv](https://docs.astral.sh/uv/): manages Python 3.11+ and dependencies automatically (no pre-installed Python needed). If `uv` is missing, the launch script can offer to install it interactively.
- **Prebuilt Release**: **no Node.js, Python, or Git required**.
- **From Source**: Node.js `20.19+` or `22.12+` (with `npm`), only needed when building or rebuilding the frontend.

> **Note**: The web interface and built-in default prompt preset are currently in Simplified Chinese.

### Option 1: Prebuilt Release (Recommended)

1. Download the latest archive from **GitHub Releases** (`OriginTheater-v*.zip` for Windows / general use, or `OriginTheater-v*.tar.gz` for Linux / macOS) and extract it to a folder of your choice.
2. **Windows**: double-click `start.bat` (or run `.\start.bat` in a terminal).
   **Linux / macOS** (requires `curl`): run `sh scripts/start.sh`.
3. If `uv` is not installed yet, the launcher prompts to install it automatically, then syncs the runtime environment and opens your browser.

To upgrade later: open **Updates (`版本更新`)** in the sidebar, click **Check for Updates**, download and verify the SHA-256 archive, then click **Restart & Apply**—the launcher swaps app files cleanly, syncs dependencies, and rolls back automatically on failure while leaving `data/` untouched. You can also upgrade manually by stopping the server, extracting the new release into a fresh folder, moving your existing `data/` folder over, and launching again.

### Option 2: Run from Source

```sh
git clone https://github.com/ZirconDeep/OriginTheater.git
cd OriginTheater
```

**Windows** (double-click `start.bat` in the repository root, or run in a terminal):

```powershell
.\start.bat
```

**Linux / macOS** (requires `curl` for readiness checks):

```sh
sh scripts/start.sh
```

The launcher syncs dependencies, builds the frontend when missing or outdated, starts the local server, and opens your browser automatically (or opens it directly if already running).

Options: `-NoBrowser` (both modes) and `-Rebuild` (source mode only) on Windows; `--no-browser` and `--rebuild` on Linux & macOS.

<details>
<summary>Manual step-by-step launch</summary>

```sh
uv sync
npm ci --prefix web
npm run build --prefix web
uv run origintheater
```

Then open `http://127.0.0.1:8765` in your browser.

</details>

### First Run

1. Open <http://127.0.0.1:8765> (the default port can be overridden via environment variable).
2. Go to **Model Settings (`模型设置`)** in the sidebar, pick a pre-seeded profile (`ollama`, `lm-studio`, `openai`) or create a new one, enter your endpoint URL, model name, and API key (if required), optionally use **Fetch Models (`获取模型列表`)** and **Test Connection (`测试连接`)**, then save—and click **Use (`使用`)** next to the profile if you are not using the default `ollama` profile.
3. Return to **Worlds (`世界列表`)**, create a new world, and start your first round in either Immersive or Creative mode.

> **Security Notice**: The server binds strictly to loopback `127.0.0.1` (default port `8765`) for single-user local use. It enforces same-origin and loopback `Host` checks against cross-site browser requests, but does not provide multi-user authentication—**do not expose it directly to the public internet**. API keys stay local in `data/credentials.json`, are never written to logs, and are masked to their last four characters in the UI.

## World Saves & Sharing

Each world lives as a self-contained plain-text directory under `data/worlds/` with its full version history, ready to back up, move, or share—without including your API keys or personal runtime settings:

```text
<world-directory>/
├── world.json            # World identity and metadata
├── index.md              # World navigation index
├── plot/                 # Story rounds: prose, player actions, and interaction logs
│   └── round-01/
│       ├── narrative.md
│       ├── player-action.md
│       └── director.jsonl
├── characters/           # Character profiles (organize freely)
├── lore/                 # Worldbuilding, locations, events, rules, and custom notes
└── .git/                 # Unified history of story, lore, and branches
```

Outside of `world.json`, `index.md`, `plot/`, and `.git/`, world files are not restricted to fixed folders or categories—plain Markdown files blend right into the world and can be read or edited in any text editor.

## More Ways to Play

OriginTheater avoids locking you into a single genre, ruleset, or playstyle—use it as an immersive interactive novel, an open tabletop sandbox, a long-form collaborative writing studio, or a multi-branch what-if playground. With a freeform prompt tree, flexible world structure, and extensible capabilities, there is plenty more to combine and explore on your own terms.

## License

Licensed under the [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE).

<p>
  <img src="https://img.shields.io/badge/License-AGPL--3.0-blue.svg?style=flat-square" alt="License: AGPL-3.0" height="16" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB.svg?style=flat-square" alt="Python 3.11+" height="16" />
  <img src="https://img.shields.io/badge/Frontend-React%2019-61DAFB.svg?style=flat-square" alt="React 19" height="16" />
</p>
