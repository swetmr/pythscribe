from importlib import import_module

def Promise(name):
    return import_module(name)

print("ready")
