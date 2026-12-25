/** The id of each view's main content, the skip link's target. */
export const CONTENT_ID = "content";

/**
 * "Skip to content": the first stop for keyboard users, past the header and
 * navigation (and, on the globe, its controls). The app routes on the URL
 * hash, so the link moves focus itself rather than changing the hash.
 */
export function SkipLink() {
    return (
        <a
            className="skip-link"
            href={`#${CONTENT_ID}`}
            onClick={(event) => {
                const target = document.getElementById(CONTENT_ID);
                if (!target)
                    return;
                event.preventDefault();
                target.focus();
                target.scrollIntoView?.({ block: "start" });
            }}
        >
            Skip to content
        </a>
    );
}
