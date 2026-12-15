# Third-party notices

cv-blinder is released under the [MIT License](LICENSE). It depends on the packages below at run time and bundles one font. Licences are as declared in each package's metadata at the version in `uv.lock`; read the package's own licence file for the full terms.

## Bundled font

- Mulish, by The Mulish Project Authors. SIL Open Font License 1.1. Bundled as `src/cv_blinder/assets/fonts/mulish-latin.woff2` and `mulish-latin-ext.woff2`. The licence text is in [`src/cv_blinder/assets/fonts/OFL.txt`](src/cv_blinder/assets/fonts/OFL.txt). Source: https://github.com/googlefonts/mulish

## Python runtime dependencies (direct and transitive)

- [annotated-doc](https://github.com/fastapi/annotated-doc) 0.0.5: MIT
- [annotated-types](https://github.com/annotated-types/annotated-types) 0.8.0: MIT
- [anyio](https://github.com/agronholm/anyio) 4.14.2: MIT
- [certifi](https://github.com/certifi/python-certifi) 2026.7.22: Mozilla Public License 2.0 (MPL 2.0)
- [cffi](https://github.com/python-cffi/cffi) 2.1.1: MIT-0
- [charset-normalizer](https://github.com/jawah/charset_normalizer) 3.4.9: MIT
- [cryptography](https://github.com/pyca/cryptography) 50.0.0: Apache-2.0 OR BSD-3-Clause
- [h11](https://github.com/python-hyper/h11) 0.16.0: MIT License
- [httpcore](https://www.encode.io/httpcore/) 1.0.9: BSD-3-Clause
- [httpx](https://github.com/encode/httpx) 0.28.1: BSD License
- [idna](https://github.com/kjd/idna) 3.18: BSD-3-Clause
- [Jinja2](https://github.com/pallets/jinja/) 3.1.6: BSD License
- [lxml](https://github.com/lxml/lxml) 6.1.1: see package
- [markdown-it-py](https://github.com/executablebooks/markdown-it-py) 4.2.0: MIT License
- [MarkupSafe](https://github.com/pallets/markupsafe/) 3.0.3: BSD-3-Clause
- [mdurl](https://github.com/executablebooks/mdurl) 0.1.2: MIT License
- [pdfminer.six](https://github.com/pdfminer/pdfminer.six) 20260107: MIT
- [pdfplumber](https://github.com/jsvine/pdfplumber) 0.11.10: MIT License
- [pillow](https://python-pillow.github.io) 12.3.0: MIT-CMU
- [pycparser](https://github.com/eliben/pycparser) 3.0: BSD-3-Clause
- [pydantic](https://github.com/pydantic/pydantic) 2.13.4: MIT
- [pydantic_core](https://github.com/pydantic) 2.46.4: MIT
- [Pygments](https://pygments.org) 2.20.0: BSD-2-Clause
- [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) 5.12.1: see package
- [python-docx](https://github.com/python-openxml/python-docx) 1.2.0: MIT License
- [rich](https://github.com/Textualize/rich) 15.0.0: MIT License
- [shellingham](https://github.com/sarugaku/shellingham) 1.5.4: ISC License (ISCL)
- [typer](https://github.com/fastapi/typer) 0.27.1: MIT
- [typing_extensions](https://github.com/python/typing_extensions) 4.16.0: PSF-2.0
- [typing-inspection](https://github.com/pydantic/typing-inspection) 0.4.3: MIT

Development tools (`pytest`, `ruff`) are not part of the runtime and are not listed.
