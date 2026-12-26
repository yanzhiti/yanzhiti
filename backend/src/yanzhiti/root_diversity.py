import random

def expand_roots(current_roots, target_roots):
    while len(current_roots) < target_roots:
        new_root = {'id': len(current_roots), 'bias': random.random()}
        current_roots.append(new_root)
    return current_roots

def inject_periodic_diversity(roots, interval=10):
    pass