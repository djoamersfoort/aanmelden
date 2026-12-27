# Agent instructions

Before completing any code change, run the full project verification suite, not only checks related to the changed files:

- Run all Django tests with `./venv/bin/python manage.py test`.
- Check formatting with `./venv/bin/black --check aanmelden`.
- Run Pylint with the Django plugin: `DJANGO_SETTINGS_MODULE=aanmelden.settings ./venv/bin/pylint --load-plugins=pylint_django aanmelden`.

The Pylint command requires `aanmelden/settings.py`. If it does not exist, create it from `aanmelden/settings.example.py` with `cp aanmelden/settings.example.py aanmelden/settings.py`. Do not overwrite an existing local settings file. If a required check cannot run because of a missing dependency or environment issue, report that explicitly rather than treating the suite as passed.