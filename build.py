#!/usr/bin/env python3
"""Unified local & CI builder for youwanmahe.fr + Academic CV.

Reads content/*.yml + HAL publications (via query_HAL.py) and generates:
  - Website HTML pages (index.html, curriculum.html, publications.html,
    community.html, outreach.html) from templates/*.html
  - LaTeX CV source (cv/cv.tex + cv/references.bib) from templates/cv.tex.j2
  - Compiled PDF (assets/files/CV.pdf) via lualatex + biber

Usage:
  python3 build.py                 # Build site + CV PDF using cached HAL data
  python3 build.py --fetch-hal     # Refresh HAL cache live, then build site + CV PDF
  python3 build.py --no-pdf        # Build HTML + cv.tex + references.bib only (fast)
  python3 build.py --serve         # Build and serve locally at http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import functools
import html
import http.server
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import jinja2
import yaml
from markupsafe import Markup

import query_HAL

ROOT = Path(__file__).resolve().parent
CONTENT_DIR = ROOT / "content"
TEMPLATES_DIR = ROOT / "templates"
CV_DIR = ROOT / "cv"
CV_PDF_DEST = ROOT / "assets" / "files" / "CV.pdf"

NAV_ITEMS = [
    {"id": "index", "label": "About me", "href": "index.html#Aboutme"},
    {"id": "curriculum", "label": "Curriculum", "href": "curriculum.html"},
    {"id": "publications", "label": "Publications", "href": "publications.html"},
    {"id": "community", "label": "Community", "href": "community.html"},
    {"id": "outreach", "label": "Outreach", "href": "outreach.html"},
]

# Inline Markdown token pattern: [label](url), **bold**, *italic*, `code`
INLINE_MD_RE = re.compile(
    r"(\[[^\]]+\]\([^)]+\)|\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)"
)

TEX_ESCAPE_MAP = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
TEX_ESCAPE_RE = re.compile("|".join(re.escape(k) for k in TEX_ESCAPE_MAP))


def tex_escape(value: Any) -> str:
    return TEX_ESCAPE_RE.sub(lambda m: TEX_ESCAPE_MAP[m.group(0)], str(value))


def tex_url(url: str) -> str:
    return str(url).replace("%", r"\%").replace("#", r"\#")


def md_html(text: Any) -> Markup:
    """Convert lightweight inline Markdown (**bold**, *italic*, `code`, [text](url)) to safe HTML."""
    s = str(text or "")
    parts: list[str] = []
    pos = 0
    for m in INLINE_MD_RE.finditer(s):
        if m.start() > pos:
            parts.append(html.escape(s[pos:m.start()]))
        tok = m.group(0)
        if tok.startswith("["):
            lm = re.match(r"^\[([^\]]+)\]\(([^)]+)\)$", tok)
            assert lm is not None
            label, url = lm.group(1), lm.group(2)
            parts.append(
                f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener">'
                f"{html.escape(label)}</a>"
            )
        elif tok.startswith("**"):
            parts.append(f"<b>{html.escape(tok[2:-2])}</b>")
        elif tok.startswith("*"):
            parts.append(f"<em>{html.escape(tok[1:-1])}</em>")
        elif tok.startswith("`"):
            parts.append(f"<code>{html.escape(tok[1:-1])}</code>")
        pos = m.end()
    if pos < len(s):
        parts.append(html.escape(s[pos:]))
    return Markup("".join(parts))


def md_tex(text: Any) -> str:
    """Convert lightweight inline Markdown (**bold**, *italic*, `code`, [text](url)) to safe LaTeX."""
    s = str(text or "")
    parts: list[str] = []
    pos = 0
    for m in INLINE_MD_RE.finditer(s):
        if m.start() > pos:
            parts.append(tex_escape(s[pos:m.start()]))
        tok = m.group(0)
        if tok.startswith("["):
            lm = re.match(r"^\[([^\]]+)\]\(([^)]+)\)$", tok)
            assert lm is not None
            label, url = lm.group(1), lm.group(2)
            parts.append(rf"\href{{{tex_url(url)}}}{{{tex_escape(label)}}}")
        elif tok.startswith("**"):
            parts.append(rf"\textbf{{{tex_escape(tok[2:-2])}}}")
        elif tok.startswith("*"):
            parts.append(rf"\emph{{{tex_escape(tok[1:-1])}}}")
        elif tok.startswith("`"):
            parts.append(rf"\texttt{{{tex_escape(tok[1:-1])}}}")
        pos = m.end()
    if pos < len(s):
        parts.append(tex_escape(s[pos:]))
    return "".join(parts)


def visible_on(item: dict[str, Any], target: str) -> bool:
    targets = item.get("show_on")
    if not targets:
        return True
    return target in targets


def select_visible(items: list[dict[str, Any]], target: str) -> list[dict[str, Any]]:
    return [item for item in (items or []) if visible_on(item, target)]


def load_yaml(name: str) -> Any:
    path = CONTENT_DIR / name
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_json_ld(profile: dict[str, Any]) -> str:
    c = profile["contact"]
    data = {
        "@context": "https://schema.org",
        "@type": "Person",
        "name": profile["name"],
        "url": profile["site_url"].rstrip("/") + "/",
        "jobTitle": profile["position"],
        "affiliation": [
            {"@type": "Organization", "name": a["name"], "url": a["url"]}
            for a in profile.get("affiliations", [])
        ],
        "sameAs": [
            f"https://github.com/{c['github']}",
            f"https://www.linkedin.com/in/{c['linkedin']}/",
            c["scholar_url"],
        ],
    }
    return json.dumps(data, ensure_ascii=False)


def make_html_env() -> jinja2.Environment:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["md_html"] = md_html
    env.filters["visible_on"] = visible_on
    env.filters["select_visible"] = select_visible
    return env


def make_tex_env() -> jinja2.Environment:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
        block_start_string=r"\BLOCK{",
        block_end_string="}",
        variable_start_string=r"\VAR{",
        variable_end_string="}",
        comment_start_string=r"\#{",
        comment_end_string="}",
        line_statement_prefix="%%",
        line_comment_prefix="%#",
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,
    )
    env.filters["tex_escape"] = tex_escape
    env.filters["tex_url"] = tex_url
    env.filters["md_tex"] = md_tex
    env.filters["visible_on"] = visible_on
    env.filters["select_visible"] = select_visible
    return env


def compile_cv_pdf(cv_dir: Path, dest_pdf: Path) -> None:
    """Compile cv/cv.tex using lualatex + biber and copy to assets/files/CV.pdf."""
    for tool in ("lualatex", "biber"):
        if shutil.which(tool) is None:
            raise RuntimeError(f"Required LaTeX tool '{tool}' not found in PATH.")

    def run(cmd: list[str]) -> None:
        res = subprocess.run(cmd, cwd=cv_dir, capture_output=True, text=True)
        if res.returncode != 0:
            tail = "\n".join((res.stdout + "\n" + res.stderr).splitlines()[-40:])
            raise RuntimeError(f"Command {' '.join(cmd)} failed (exit {res.returncode}):\n{tail}")

    lualatex_cmd = ["lualatex", "-interaction=nonstopmode", "-halt-on-error", "cv.tex"]
    run(lualatex_cmd)
    run(["biber", "cv"])
    run(lualatex_cmd)
    run(lualatex_cmd)

    built_pdf = cv_dir / "cv.pdf"
    if not built_pdf.exists():
        raise RuntimeError("lualatex finished without producing cv/cv.pdf")

    dest_pdf.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(built_pdf, dest_pdf)

    # Clean auxiliary TeX build files
    for ext in (".aux", ".bbl", ".bcf", ".blg", ".log", ".out", ".run.xml", ".toc"):
        aux = cv_dir / f"cv{ext}"
        if aux.exists():
            aux.unlink()
    print(f"✅ Compiled CV PDF -> {dest_pdf.relative_to(ROOT)}")


def build(fetch_hal: bool = False, compile_pdf: bool = True) -> None:
    profile = load_yaml("profile.yml")
    education = load_yaml("education.yml") or []
    experience = load_yaml("experience.yml") or []
    teaching = load_yaml("teaching.yml") or []
    community = load_yaml("community.yml") or {}
    outreach = load_yaml("outreach.yml") or []

    pub_cfg, all_pubs = query_HAL.load_publications(fetch=fetch_hal)
    web_pubs = query_HAL.group_for_target(all_pubs, pub_cfg, "website")
    cv_pubs = query_HAL.group_for_target(all_pubs, pub_cfg, "cv")
    highlight_author = pub_cfg.get("highlight_author", profile["name"])

    # 1. Generate cv/references.bib
    n_bib = query_HAL.write_bibtex(cv_pubs, CV_DIR / "references.bib", highlight_author=highlight_author)
    print(f"✅ Generated cv/references.bib ({n_bib} entries)")

    # 2. Generate HTML pages
    html_env = make_html_env()
    suffix = profile["seo"]["title_suffix"]
    common = {
        "profile": profile,
        "nav_items": NAV_ITEMS,
    }

    pages = [
        (
            "index.html",
            {
                "active_page": "index",
                "page_title": profile["seo"]["home_title"],
                "page_description": profile["seo"]["home_description"],
                "json_ld": build_json_ld(profile),
            },
        ),
        (
            "curriculum.html",
            {
                "active_page": "curriculum",
                "page_title": f"Curriculum – {suffix}",
                "page_description": f"Curriculum vitae of {profile['name']}, PhD student in AI for neuroimaging.",
            },
        ),
        (
            "publications.html",
            {
                "active_page": "publications",
                "page_title": f"Publications – {suffix}",
                "page_description": f"Publications, posters and talks by {profile['name']} on stroke imaging, anomaly detection and deep learning.",
                "publications_by_category": web_pubs,
                "highlight_author": highlight_author,
            },
        ),
        (
            "community.html",
            {
                "active_page": "community",
                "page_title": f"Community – {suffix}",
                "page_description": f"Conferences, seminars and awards of {profile['name']}.",
                "community": community,
            },
        ),
        (
            "outreach.html",
            {
                "active_page": "outreach",
                "page_title": f"Outreach – {suffix}",
                "page_description": f"Science outreach by {profile['name']}: talks for high school students, Brain Week, Fête de la science and Ma thèse, une sacrée histoire.",
                "outreach": outreach,
            },
        ),
    ]

    for filename, ctx in pages:
        tpl = html_env.get_template(filename)
        rendered = tpl.render(**common, **ctx)
        (ROOT / filename).write_text(rendered, encoding="utf-8")
    print(f"✅ Generated {len(pages)} HTML pages")

    # 3. Generate cv/cv.tex
    tex_env = make_tex_env()
    cv_tex = tex_env.get_template("cv.tex.j2").render(
        profile=profile,
        education=education,
        experience=experience,
        teaching=teaching,
        community=community,
        outreach=outreach,
        cv_publications_by_category=cv_pubs,
    )
    (CV_DIR / "cv.tex").write_text(cv_tex, encoding="utf-8")
    print("✅ Generated cv/cv.tex")

    # 4. Compile CV PDF (optional)
    if compile_pdf:
        compile_cv_pdf(CV_DIR, CV_PDF_DEST)


def serve(port: int) -> None:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    print(f"🌐 Serving locally at http://127.0.0.1:{port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build youwanmahe.fr website and Academic CV.")
    parser.add_argument("--fetch-hal", action="store_true", help="Refresh publications live from HAL API")
    parser.add_argument("--no-pdf", action="store_true", help="Skip LuaLaTeX PDF compilation")
    parser.add_argument("--serve", action="store_true", help="Serve the built site locally after building")
    parser.add_argument("--port", type=int, default=8000, help="Port for --serve (default: 8000)")
    args = parser.parse_args()

    try:
        build(fetch_hal=args.fetch_hal, compile_pdf=not args.no_pdf)
    except Exception as e:
        print(f"❌ Build failed: {e}", file=sys.stderr)
        return 1

    if args.serve:
        serve(args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
