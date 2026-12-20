# Third-party notices (packages/paperdraw)

`upstream/` is an unmodified copy of [xzx34/PaperDraw](https://github.com/xzx34/PaperDraw)
at the commit in `UPSTREAM.json`, except that the `CLAUDE.md` symlink is removed.
`MANIFEST.sha256` pins every file. kstack's own files here (`installed.py`, `install.sh`,
`bin/paperdraw`, `manifest.py`, `tests/`) replace upstream's machine-specific install step.

| Part | Licence | Where |
|---|---|---|
| PaperDraw code, guides and roles | Apache-2.0, copyright its authors | `upstream/LICENSE` |
| Reference figure `kinds/first-figure/pool/trustgen-f1.png`: Figure 1 of "TrustGen: A Platform of Dynamic Benchmarking on the Trustworthiness of Generative Foundation Models" (Y. Huang et al., ICLR 2026), cut from that paper; the same figure is Figure 5 of the arXiv:2502.14296 survey | CC BY 4.0, unchanged | `upstream/kinds/first-figure/pool/README.md` |
| Fonts Lexend and Roboto Serif (static instances) | SIL Open Font License 1.1 | `upstream/fonts/*-OFL.txt` |
| PyMuPDF | AGPL-3.0 | **Not vendored.** Installed by pip into the venv at install time and used only as a library by upstream's scripts. |

Other Python dependencies (fonttools, pillow, numpy, matplotlib) are installed by pip and keep their own licences.
