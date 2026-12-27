// Async operations capture identities, not counters. Replacing a key invalidates
// only work that depends on that part of the store.
export const epochs = {
    session: {},
    snapshotReplacement: {},
    txMutation: {},
    hidden: {},
};
