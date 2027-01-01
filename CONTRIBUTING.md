# Contributing

Thanks for helping someone find a job.

```sh
git clone https://github.com/shriatluri/seek.git && cd seek
python3 -m unittest discover -s tests -t .     # a few seconds, offline
bin/seek demo maya                             # the whole thing with an invented person
```

There is nothing to install: Python 3.9 or newer and its standard library.

## Before you open a pull request

- The tests pass, and a change in behavior has a test.
- `python3 scripts/smoke.py` passes if you touched a source, `reach` or the page. It tries the whole of seek on live data, in a
  temporary folder, in about a minute and a half, and sends nothing.
- `python3 scripts/check_private.py` finds nothing. It looks for your own details in your change and its commits.
- Examples use invented people and companies, with addresses under `.example`.

`CLAUDE.md` explains how the code is laid out and why. Its "Rules that do not bend" apply to every change. The ones most
often met: no code path sends mail except the page's Send button, no personal emails or phone numbers, and no site is asked
faster than it allows.

## Good first changes

- **A job source.** One module in `seek/sources/` that returns postings in the shape `seek/sources/__init__.py` describes,
  and a `Source` class in `seek/scan.py`.
- **A venture firm's or a company's board.** A line in `seek/vc_seed.json` or `seek/boards_seed.json`.
- **A person.** Add them to `people` in `seek/demo.json`, play them with `seek demo <name>`, and give them a folder in
  `personas/` like the others.
