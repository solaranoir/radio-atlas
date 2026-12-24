import { useEffect, useRef, useState } from "react";

/** Width of the element, tracked with ResizeObserver (``fallback`` without it). */
export function useElementWidth<T extends HTMLElement>(fallback = 640) {
    const ref = useRef<T>(null);
    const [width, setWidth] = useState(fallback);
    useEffect(() => {
        const element = ref.current;
        if (!element || typeof ResizeObserver === "undefined")
            return;
        const observer = new ResizeObserver(([entry]) => {
            const measured = Math.floor(entry.contentRect.width);
            if (measured > 0)
                setWidth((previous) => (previous === measured ? previous : measured));
        });
        observer.observe(element);
        return () => observer.disconnect();
    }, []);
    return [ref, width] as const;
}
