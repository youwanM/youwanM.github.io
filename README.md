# youwanmahe.fr & Academic CV

Single-source-of-truth repository for my personal academic website (**youwanmahe.fr**) and LaTeX **CV**.

All content lives in human-readable YAML files under `content/` (supporting inline Markdown: `**bold**`, `*italic*`, `` `code` ``, `[links](url)`). Running `python3 build.py` compiles **both** the static HTML website and the LuaLaTeX CV PDF (`assets/files/CV.pdf`).

## Repository structure

- `content/` — Single source of truth:
  - `profile.yml` — Bio, contact info, affiliations, social links
  - `education.yml` — Degrees
  - `experience.yml` — Research positions & internships
  - `teaching.yml` — Courses taught
  - `community.yml` — Conferences, seminars & awards
  - `outreach.yml` — Science outreach activities
  - `publications.yml` — HAL configuration (categories, whitelist/exclude per target, field overrides, manual entries)
- `templates/` — Shared Jinja2 templates for the website (`base.html`, `*.html`) and LaTeX CV (`cv.tex.j2`)
- `cv/` — LaTeX class (`resume.cls`), local fonts (`fonts/`), and generated `cv.tex` + `references.bib`
- `data/hal_cache.json` — Local cache of the last HAL API response (enables instant offline builds)
- `query_HAL.py` — Fetches HAL publications, applies `content/publications.yml` filters/overrides, and generates `cv/references.bib`
- `build.py` — Unified builder for HTML pages + CV PDF + local preview server
- `.github/workflows/build.yml` — GitHub Actions CI (runs **only** on `main`, weekly Monday HAL refresh, or manual dispatch — never on `dev`)

## Editing & building locally

Install Python dependencies once:

```bash
pip install -r requirements.txt
```

Edit any file in `content/`, then run:

```bash
# Build HTML + CV PDF using cached HAL data (fast, works offline)
python3 build.py

# Refresh publications live from HAL, then build everything
python3 build.py --fetch-hal

# Build HTML + cv.tex only (skip LuaLaTeX PDF compilation)
python3 build.py --no-pdf

# Build and start a local preview server at http://127.0.0.1:8000
python3 build.py --serve
```

## Controlling Website vs CV visibility

Any item in `content/*.yml` accepts an optional `show_on` list (defaults to both):

```yaml
show_on: [website]       # Website only
show_on: [cv]            # CV only
show_on: [website, cv]   # Both (default)
```

For publications, edit `content/publications.yml` to whitelist/exclude specific HAL IDs separately for `website` and `cv`, override individual fields (`title`, `year`, `venue`, `authors`, `category`, etc.), or add `manual` entries not yet on HAL.

## Going live (when ready to merge `dev` → `main`)

1. Merge `dev` into `main` and push.
2. In GitHub repository **Settings → Pages → Build and deployment**, set **Source** to **GitHub Actions**.
3. The workflow in `.github/workflows/build.yml` will build both the website and `CV.pdf` and deploy automatically on every push to `main` and every Monday morning for HAL updates.

## CSS & Template credit

Website styling is based on the **Browny** template (ThemeSINE). Template stylesheets (`style.css`, `responsive.css`) are untouched; customizations live in `assets/css/custom.css` and `assets/css/stylepubli.css`.
