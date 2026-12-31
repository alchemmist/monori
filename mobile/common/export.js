import { native } from "@platform/bridge.js";
// The web workbook exporter uses an object URL. Android needs a system document picker.
document.addEventListener(
    "click",
    async (event) => {
        const link = event.target.closest?.("a[download]");
        if (!link || !link.href.startsWith("blob:")) return;
        event.preventDefault();
        try {
            const blob = await (await fetch(link.href)).blob();
            if (!link.download.endsWith(".xlsx") || blob.size > 24 * 1024 * 1024)
                throw new Error("Unsupported file or export over 24 MB.");
            const body = await new Promise((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result.split(",")[1]);
                reader.onerror = reject;
                reader.readAsDataURL(blob);
            });
            await native("export", { body });
        } catch (e) {
            alert(e.message);
        }
    },
    true,
);
