"""Load the existing skill scripts (their folder names have hyphens) so their tested logic is reused."""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
_CACHE = {}


def load(folder, name):
    key = (folder, name)
    if key not in _CACHE:
        path = os.path.join(ROOT, folder, name + ".py")
        spec = importlib.util.spec_from_file_location("legacy_" + name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CACHE[key] = mod
    return _CACHE[key]


def scan():
    return load("trader-scanner", "scan")


def news():
    return load("trader-news", "news")


def entry():
    return load("trader-entry", "entry")


def exit_():
    return load("trader-exit", "exit")


def size():
    return load("trader-budget", "size")


def risk():
    return load("trader-risk", "check")


def alerts():
    return load("trader-alerts", "alerts")
