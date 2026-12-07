import { useEffect, useRef, useState, type FormEvent } from "react";
import { flagStory, type FlagCategory } from "../api/qsoStories";
import { FLAG_CATEGORIES } from "./presentation";

const MAX_COMMENT = 500;

/** Report a problem with a story; it goes to the human review queue. */
export function FlagForm({ storyId, onDone }: { storyId: string; onDone: () => void }) {
    const [category, setCategory] = useState<FlagCategory>("wrong");
    const [comment, setComment] = useState("");
    const [state, setState] = useState<{ sending: boolean; thanks: string | null; error: string | null }>({ sending: false, thanks: null, error: null });
    const thanks = useRef<HTMLParagraphElement>(null);
    // The form (and its focused Send button) goes away: keep focus in the panel.
    useEffect(() => {
        if (state.thanks)
            thanks.current?.focus();
    }, [state.thanks]);

    async function submit(event: FormEvent) {
        event.preventDefault();
        setState({ sending: true, thanks: null, error: null });
        try {
            const response = await flagStory(storyId, category, comment.trim() || null);
            setState({ sending: false, thanks: response.message, error: null });
        }
        catch (error) {
            setState({ sending: false, thanks: null, error: error instanceof Error ? error.message : "The flag couldn't be sent." });
        }
    }

    if (state.thanks)
        return <p ref={thanks} className="story-flag__thanks" role="status" tabIndex={-1}>{state.thanks}</p>;

    return (
        <form className="story-flag" onSubmit={submit} aria-label="Flag this story">
            <label className="filter-control">
                <span className="filter-control__label">What's the problem?</span>
                <select className="filter-control__select" value={category} onChange={(event) => setCategory(event.target.value as FlagCategory)}>
                    {FLAG_CATEGORIES.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                </select>
            </label>
            <label className="filter-control">
                <span className="filter-control__label">Details (optional)</span>
                <textarea className="filter-control__select story-flag__comment" maxLength={MAX_COMMENT} rows={3} value={comment} onChange={(event) => setComment(event.target.value)} />
            </label>
            {state.error && <p role="alert">{state.error}</p>}
            <div className="story-flag__actions">
                <button type="submit" className="secondary-button" disabled={state.sending}>{state.sending ? "Sending…" : "Send"}</button>
                <button type="button" className="secondary-button" onClick={onDone}>Cancel</button>
            </div>
        </form>
    );
}
