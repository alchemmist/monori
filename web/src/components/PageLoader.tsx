import { useLayoutEffect, useRef } from "react";

let frame = 0;

function reveal() {
    const cover = document.querySelector(".loader-overlay");
    if (!cover || !cover.classList.contains("covering")) return;
    cancelAnimationFrame(frame);
    // Let redirects, nested Suspense and layout measurements settle before uncovering.
    frame = requestAnimationFrame(() => {
        frame = requestAnimationFrame(() => {
            if (!document.querySelector(".page-loader")) cover.classList.remove("covering");
        });
    });
}

export function LoaderOverlay() {
    useLayoutEffect(reveal, []);
    return null;
}

export default function PageLoader() {
    const status = useRef<HTMLDivElement>(null);
    useLayoutEffect(() => {
        const cover = document.querySelector(".loader-overlay");
        if (cover && (!status.current?.closest(".layout") || cover.getAnimations().length)) {
            cover.classList.add("covering");
        }
        return reveal;
    }, []);
    return (
        <div ref={status} className="page-loader" role="status" aria-label="Loading">
            <div className="mint" aria-hidden="true">
                <span className="mint__coin">
                    <i />
                    <i />
                    <i />
                </span>
                <span className="mint__star" />
                <span className="mint__star" />
                <span className="mint__star" />
            </div>
        </div>
    );
}
