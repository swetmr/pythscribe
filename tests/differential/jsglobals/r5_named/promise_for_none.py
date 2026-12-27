from importlib import import_module

def load(name):
    return import_module(name)

print('ready')
for Promise in [1, 2]:
    pass
print(Promise)
