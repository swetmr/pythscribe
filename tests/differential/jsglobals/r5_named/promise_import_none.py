from importlib import import_module

def load(name):
    return import_module(name)

print('ready')
import math as Promise
print(Promise.floor(2.5))
