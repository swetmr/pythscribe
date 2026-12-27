from importlib import import_module

def load(name):
    return import_module(name)

print('ready')
Promise = {'a': 1}
print(Promise)
