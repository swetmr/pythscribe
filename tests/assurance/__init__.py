"""Evidence-record tests (spec 25-09-26-lib-unified-evidence-schema).

A package so its conftest imports as ``assurance.conftest`` and never shadows
``tests/pythscribe/conftest.py`` (whose tests do ``from conftest import REPO``)
when both suites are collected in one pytest run (pip_suite_gate.sh).
"""
