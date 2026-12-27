from importlib import import_module

def load(name):
    return import_module(name)

print('ready')
class Promise:
    pass
print(Promise.__name__)
