# Josh's website

Code for https://www.joshengels.com/

site infra mostly written by [rudolf](https://github.com/LRudL/site).

**setup**

- `python3 -m venv venv`
- `source venv/bin/activate`
- `pip install -r requirements.txt`
- `python -m build` (or `chmod +x autoreload.sh` and `./autoreload.sh` to autoreload build)
- `python -m http.server` and navigate to `out/index.html`

## Family history

Build the private project separately for `https://www.joshengels.com/family-history/`.
Point the importer at its compiled export directory outside this checkout.

```sh
python3 import_family_history.py /path/to/export --check
python3 import_family_history.py /path/to/export
```

The first command validates and reports changes without writing. The second replaces
only `out/family-history/`, removing stale files. Use `--site-root PATH` to target
another site directory. Review the result before publishing. Everything in the
committed export will be public. The importer runs locally and never runs Git.
