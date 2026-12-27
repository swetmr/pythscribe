from importlib import import_module

def load(name):
    return import_module(name)

print('ready')
class Promise(Exception):
    pass
try:
    raise Promise('p')
except Promise as e:
    print(type(e).__name__, e)
