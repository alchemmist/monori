export function remember<T>(cache: Map<string, T>, key: string, value: T) {
    cache.set(key, value);
    if (cache.size > 64) cache.delete(cache.keys().next().value!);
}
