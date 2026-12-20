<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="design/PRAVIN-952006/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="design/PRAVIN-952006/banner-light.svg">
    <img alt="TARTARUS — Nothing stays hidden in the abyss." src="design/PRAVIN-952006/banner-light.svg" width="100%">
  </picture>
</p>

<h1 align="center">Nothing stays hidden in the abyss.</h1>

<p align="center">
  <b>Drop a CTF image. Watch every secret surface.</b><br>
  An open-source steganalysis workbench, ink-drawn and built from scratch during <a href="https://events.geekhaven.in/">OpenCode ’26</a>.
</p>

<p align="center">
  <a href="https://events.geekhaven.in/"><img alt="OpenCode ’26" src="https://img.shields.io/badge/OpenCode-’26-b3152f?style=for-the-badge&labelColor=1c1714"></a>
  <a href="https://github.com/opencodeiiita/Tartarus/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/opencodeiiita/Tartarus/ci.yml?branch=main&style=for-the-badge&label=CI&labelColor=1c1714&color=2f6842"></a>
  <a href="LICENSE"><img alt="Licence: MIT" src="https://img.shields.io/badge/licence-MIT-b3152f?style=for-the-badge&labelColor=1c1714"></a>
  <a href="CONTRIBUTING.md"><img alt="PRs welcome" src="https://img.shields.io/badge/PRs-welcome-f5c6d1?style=for-the-badge&labelColor=1c1714"></a>
</p>

<p align="center">
  <a href="#-what-it-does">What it does</a> &nbsp;✦&nbsp;
  <a href="#-how-it-works">How it works</a> &nbsp;✦&nbsp;
  <a href="#-the-look">The look</a> &nbsp;✦&nbsp;
  <a href="#-get-started">Get started</a> &nbsp;✦&nbsp;
  <a href="#-contribute">Contribute</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/divider-dark.svg">
    <img alt="" src="docs/assets/readme/divider-light.svg" width="100%">
  </picture>
</p>

## ❀ What it does

A CTF image rarely looks suspicious. The flag can sit in the last bit of every pixel, in a comment no viewer shows, or in a ZIP glued on after the image ends. **TARTARUS runs the tools a CTF player would run, all at once, and lays out what each one found.**

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>🔍 Many tools, one upload</h3>
      file, exiftool, strings, pngcheck, zsteg, steghide and binwalk run side by side. Each finding appears the moment its tool finishes.
    </td>
    <td width="33%" valign="top">
      <h3>🧩 All 32 bit planes</h3>
      Red, green, blue and alpha, split into every bit from 7 to 0. Text hiding in plane 0 jumps out at a glance.
    </td>
    <td width="33%" valign="top">
      <h3>🧾 Bytes that tell the truth</h3>
      A hex view that marks the file's structure, data after its end, and the flag itself in the raw bytes.
    </td>
  </tr>
  <tr>
    <td width="33%" valign="top">
      <h3>🔑 Passphrase support</h3>
      Got a password from the challenge? Pass it to steghide straight from the upload screen.
    </td>
    <td width="33%" valign="top">
      <h3>📦 Carved files, ready to grab</h3>
      Archives and files found inside the image are pulled out safely, never opened on the server, and ready to download.
    </td>
    <td width="33%" valign="top">
      <h3>🌙 Day and night</h3>
      A paper-white day mode and an ink-black night mode. Your choice is remembered.
    </td>
  </tr>
</table>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/divider-dark.svg">
    <img alt="" src="docs/assets/readme/divider-light.svg" width="100%">
  </picture>
</p>

## ❀ How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/flow-dark.svg">
    <img alt="Drop an image, validate it, queue it, analyze it with 8 tools in parallel, and reveal flags, bit planes and hex." src="docs/assets/readme/flow-light.svg" width="100%">
  </picture>
</p>

A **FastAPI** service checks the upload by its real bytes, not its name, and queues it in **Redis**. An **RQ worker** runs every analyzer in its own sandbox and saves each result in **MongoDB**, and the results page fills in live. Every upload and result is deleted after 24 hours.

### Built so far

- [x] Frontend app shell with every route, design tokens and the day/night toggle
- [x] FastAPI backend with config and a health route
- [x] MongoDB connection, data models and repository layer, with tests
- [x] One-command Docker Compose stack: web, api, worker, redis and mongo
- [x] CI on every pull request
- [x] Brand identity and a full UI/UX design system
- [x] A growing corpus of original CTF sample images and wiki articles

### Coming up

Secure uploads · the job queue · every analyzer · the bit-plane engine · the results workbench · live progress · the hex view · rate limiting · end-to-end tests · a demo CTF pack

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/divider-dark.svg">
    <img alt="" src="docs/assets/readme/divider-light.svg" width="100%">
  </picture>
</p>

## ❀ The look

Ink on paper, one crimson accent, cherry blossom and waves. The look of TARTARUS was picked through two design competitions.

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="design/PRAVIN-952006/mark-dark.svg">
        <img alt="TARTARUS mark" src="design/PRAVIN-952006/mark-light.svg" width="140">
      </picture>
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="design/PRAVIN-952006/seal-dark.svg">
        <img alt="TARTARUS FOUND seal" src="design/PRAVIN-952006/seal-light.svg" width="140">
      </picture>
      <h3>Brand identity</h3>
      An eye inside a broken ink circle, waves below, two petals drifting up.<br>
      by <a href="https://github.com/PRAVIN-952006"><b>@PRAVIN-952006</b></a><br>
      <a href="design/PRAVIN-952006/"><code>design/PRAVIN-952006/</code></a>
    </td>
    <td width="50%" align="center" valign="top">
      <br>
      <h3>UI/UX design system</h3>
      Every screen at desktop and phone size, a components page, and the tokens the frontend follows. Night first, with a full paper day mode.<br><br>
      by <a href="https://github.com/VyomVyas4765"><b>@VyomVyas4765</b></a><br>
      <a href="design/VyomVyas4765/"><code>design/VyomVyas4765/</code></a>
    </td>
  </tr>
</table>

> [!TIP]
> **Building a screen?** Match it to [`design/VyomVyas4765/`](design/VyomVyas4765/), use only the tokens in `frontend/src/styles/tokens.css`, and take the logo and seal from [`design/PRAVIN-952006/`](design/PRAVIN-952006/).

### Made with

<p>
  <img alt="React" src="https://img.shields.io/badge/React_19-1c1714?style=for-the-badge&logo=react&logoColor=f5c6d1">
  <img alt="Vite" src="https://img.shields.io/badge/Vite-1c1714?style=for-the-badge&logo=vite&logoColor=f5c6d1">
  <img alt="Tailwind CSS" src="https://img.shields.io/badge/Tailwind_v4-1c1714?style=for-the-badge&logo=tailwindcss&logoColor=f5c6d1">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-1c1714?style=for-the-badge&logo=fastapi&logoColor=f5c6d1">
  <img alt="Python" src="https://img.shields.io/badge/Python_3.12-1c1714?style=for-the-badge&logo=python&logoColor=f5c6d1">
  <img alt="Redis" src="https://img.shields.io/badge/Redis-1c1714?style=for-the-badge&logo=redis&logoColor=f5c6d1">
  <img alt="MongoDB" src="https://img.shields.io/badge/MongoDB-1c1714?style=for-the-badge&logo=mongodb&logoColor=f5c6d1">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-1c1714?style=for-the-badge&logo=docker&logoColor=f5c6d1">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/divider-dark.svg">
    <img alt="" src="docs/assets/readme/divider-light.svg" width="100%">
  </picture>
</p>

## ❀ Get started

You need [Git](https://git-scm.com/downloads), [Node.js](https://nodejs.org/en/download) 22.13+ (22.x) or 24.x, and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv downloads Python 3.12 for you.

```sh
git clone https://github.com/YOUR_USERNAME/Tartarus.git
cd Tartarus
git remote add upstream https://github.com/opencodeiiita/Tartarus.git
```

<details>
<summary><b>🐳 Run everything with Docker (recommended)</b></summary>
<br>

With Docker and Compose v2 running, from the repository root:

```sh
docker compose up --build
```

| Command | What it does |
| --- | --- |
| `make up` | Builds images and starts all five services. |
| `make down` | Stops the containers and keeps the data volumes. |
| `make logs` | Streams logs from every service. |
| `make reset` | Stops containers and **deletes the `mongo_data` and `uploads_data` volumes and all their data**. |

Check it:

```sh
docker compose ps
curl -i http://localhost:5173/api/health
```

`redis`, `mongo` and `api` should be `healthy`, and `curl` should return `HTTP/1.1 200 OK` with `"status":"ok"`. The app is at `http://localhost:5173` and the API docs at `http://localhost:8000/docs`.

</details>

<details>
<summary><b>🎨 Frontend only</b></summary>
<br>

```sh
cd frontend
npm ci
npm run dev
```

Open the link Vite prints. On Windows, use `npm.cmd` if PowerShell blocks `npm.ps1`.

</details>

<details>
<summary><b>⚙️ Backend only</b></summary>
<br>

```sh
cd backend
uv sync --locked
uv run --locked python -c "import fastapi, numpy, PIL, pymongo, redis, rq; print('Backend dependencies OK')"
```

Keep the lockfiles in Git. Don't commit `.venv/`, `node_modules/` or `.env` files.

</details>

### Find your way around

| Path | What lives here |
| --- | --- |
| [`frontend/`](frontend/) | The React app: `src/pages/`, `src/components/`, `src/hooks/`, `src/lib/`, `src/styles/` |
| [`backend/`](backend/) | FastAPI: `app/api/` routes, `app/analyzers/` analysis, `app/workers/` jobs, `app/db/` and `app/models/` data, `tests/` |
| [`samples/`](samples/) | Original, harmless CTF images to test against |
| [`docs/wiki/`](docs/wiki/) | Articles on image formats and steganography tricks |
| [`design/`](design/) | The chosen brand and UI design |
| [`contributors/`](contributors/) | One file per contributor |

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/divider-dark.svg">
    <img alt="" src="docs/assets/readme/divider-light.svg" width="100%">
  </picture>
</p>

## ❀ Contribute

> [!IMPORTANT]
> Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [AI Policy](AI_POLICY.md) before you claim an issue.

1. **Pick an issue** on [GitHub Issues](https://github.com/opencodeiiita/Tartarus/issues). Check its type, prerequisites and deadline.
2. **Claim it** (first-come only): comment `/claim <word>` with the word from `#tartarus` on the OpenCode Discord. A mentor assigns you, and you have 48 hours to open a PR. Open-for-all and competitive issues need no claim.
3. **Branch** from the latest `main` and keep the change focused.
4. **Open a PR** whose first line is `Issue: #<number>` and second line `Closes #<number>`. Fill in the template and explain your work in your own words.

**About AI:** you may use it, but you must understand and explain every line you submit, and say how you used it. For 40- and 50-point issues, be ready for a short Discord call.

> [!CAUTION]
> Use only original images with harmless flags like `TARTARUS{example}`. No personal data, real credentials or malware. Treat every upload as untrusted. See [SECURITY.md](SECURITY.md).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/divider-dark.svg">
    <img alt="" src="docs/assets/readme/divider-light.svg" width="100%">
  </picture>
</p>

## ❀ The people in the abyss

<p align="center">
  <a href="https://github.com/opencodeiiita/Tartarus/graphs/contributors">
    <img alt="Contributors" src="https://contrib.rocks/image?repo=opencodeiiita/Tartarus">
  </a>
</p>

<p align="center">
  <b>Mentors</b><br>
  <a href="https://github.com/abhishekbaryaiiita">@abhishekbaryaiiita</a> &nbsp;✦&nbsp; <a href="https://github.com/HkHacker22">@HkHacker22</a><br>
  GeekHaven Cybersecurity Wing · IIIT Allahabad
</p>

<p align="center">
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="AI_POLICY.md">AI Policy</a> ·
  <a href="CODE_OF_CONDUCT.md">Code of Conduct</a> ·
  <a href="SECURITY.md">Security</a>
</p>

<br>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="design/PRAVIN-952006/seal-dark.svg">
    <img alt="FOUND" src="design/PRAVIN-952006/seal-light.svg" width="90">
  </picture>
</p>

<p align="center">
  <sub>Inspired by <a href="https://github.com/Zeecka/AperiSolve">Aperi’Solve</a> (MIT). Written from scratch, with no Aperi’Solve code copied.<br>
  Released under the <a href="LICENSE">MIT License</a>. Brand by @PRAVIN-952006 · UI/UX by @VyomVyas4765.</sub>
</p>
