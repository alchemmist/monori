/** Use the published civil day for the demo, never shift individual ledger dates. */
export function reportDate(asOf?: string) {
    return asOf != null ? new Date(`${asOf}T12:00:00`) : new Date();
}
