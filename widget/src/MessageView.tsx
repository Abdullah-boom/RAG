import { useState } from "react";
import Markdown from "react-markdown";
import type { Message } from "./App";
import type { Item } from "./api";
import { priceLabel, rs } from "./format";

type OnAdd = (item: Item, size?: string) => void;
/** Confirm / Cancel under the bot's order summary (only the latest one, while nothing has changed). */
export type ConfirmControls = { onConfirm: () => void; onCancel: () => void };
export type OnFeedback = (messageId: string, rating: "up" | "down", comment?: string) => Promise<unknown>;
type Props = {
  message: Message;
  disabled: boolean;
  onRetry: (q: string) => void;
  onAdd: OnAdd;
  confirm?: ConfirmControls;
  onFeedback?: OnFeedback;
};

/** Thumbs under an answer. A thumbs down opens an optional comment box (what was wrong); sending it or skipping
 *  both keep the rating. The team reviews these with `make review`; nothing changes the bot by itself. */
function Feedback({ messageId, onFeedback }: { messageId: string; onFeedback: OnFeedback }) {
  const [rated, setRated] = useState<"up" | "down" | null>(null);
  const [asking, setAsking] = useState(false);
  const [comment, setComment] = useState("");
  const [state, setState] = useState<"idle" | "sent" | "failed">("idle");

  const send = (rating: "up" | "down", text?: string) =>
    onFeedback(messageId, rating, text).then(
      () => setState("sent"),
      () => setState("failed"),
    );

  if (asking) {
    return (
      <form
        className="cz-feedback-comment"
        onSubmit={(e) => {
          e.preventDefault();
          setAsking(false);
          void send("down", comment.trim());
        }}
      >
        <input
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          maxLength={500}
          placeholder="What was wrong? (optional)"
          aria-label="What was wrong with this answer? (optional)"
          autoFocus
          dir="auto"
        />
        <button type="submit" className="cz-link">Send</button>
        <button type="button" className="cz-link" onClick={() => setAsking(false)}>Skip</button>
      </form>
    );
  }
  return (
    <div className="cz-feedback" role="group" aria-label="Was this answer helpful?">
      <button
        className={`cz-thumb ${rated === "up" ? "is-on" : ""}`}
        aria-pressed={rated === "up"}
        aria-label="Helpful"
        title="Helpful"
        onClick={() => {
          setRated("up");
          void send("up");
        }}
      >
        👍
      </button>
      <button
        className={`cz-thumb ${rated === "down" ? "is-on" : ""}`}
        aria-pressed={rated === "down"}
        aria-label="Not helpful"
        title="Not helpful"
        onClick={() => {
          setRated("down");
          setAsking(true);
          void send("down");
        }}
      >
        👎
      </button>
      {state === "sent" && <span className="cz-muted">Thanks for the feedback</span>}
      {state === "failed" && <span className="cz-muted">Couldn't send that</span>}
    </div>
  );
}

// react-markdown renders no raw HTML, so model output can't inject markup into the host page.
const mdComponents = {
  a: (props: React.AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={props.href} target="_blank" rel="noopener noreferrer">
      {props.children}
    </a>
  ),
};

function ItemCard({ item, disabled, onAdd }: { item: Item; disabled: boolean; onAdd: OnAdd }) {
  const [imgOk, setImgOk] = useState(Boolean(item.image_url));
  const [picking, setPicking] = useState(false);
  const sizes = item.sizes ?? [];
  const available = item.available !== false;
  return (
    <div className={`cz-card ${available ? "" : "is-unavailable"}`}>
      {imgOk && item.image_url && (
        <img className="cz-card-img" src={item.image_url} alt="" loading="lazy" onError={() => setImgOk(false)} />
      )}
      <div className="cz-card-body">
        <div className="cz-card-name" dir="auto">
          {item.name}
        </div>
        {(item.type || item.category) && (
          <div className="cz-card-cat">
            {/* what it is first ("Pizza"), then the menu range customers may recognise */}
            {[item.type && item.type[0].toUpperCase() + item.type.slice(1), item.category].filter(Boolean).join(" · ")}
          </div>
        )}
        <div className="cz-card-price">{priceLabel(item)}</div>
        {available && picking ? (
          <div className="cz-sizes" role="group" aria-label={`Choose a size for ${item.name}`}>
            {sizes.map((s) => (
              <button
                key={s.size}
                className="cz-size"
                disabled={disabled}
                onClick={() => {
                  setPicking(false);
                  onAdd(item, s.size);
                }}
              >
                {s.size} <span className="cz-muted">{rs(s.price)}</span>
              </button>
            ))}
          </div>
        ) : available ? (
          <button
            className="cz-card-add"
            disabled={disabled}
            onClick={() => (sizes.length > 1 ? setPicking(true) : onAdd(item, sizes[0]?.size))}
          >
            Add to cart
          </button>
        ) : (
          <div className="cz-card-na">Not available now</div>
        )}
      </div>
    </div>
  );
}

export default function MessageView({ message, disabled, onRetry, onAdd, confirm, onFeedback }: Props) {
  const { role, text, items, error, retry, messageId } = message;
  return (
    <>
      <div className={`cz-row cz-row-${role}`}>
        <div className={`cz-bubble ${error ? "is-error" : ""}`} dir="auto">
          {role === "assistant" && !error ? <Markdown components={mdComponents}>{text}</Markdown> : text}
          {error && retry && (
            <button className="cz-link cz-retry" onClick={() => onRetry(retry)} disabled={disabled}>
              Try again
            </button>
          )}
        </div>
      </div>
      {confirm && (
        <div className="cz-confirm-row" role="group" aria-label="Place this order?">
          <button className="cz-confirm-btn" onClick={confirm.onConfirm} disabled={disabled}>
            Confirm order
          </button>
          <button className="cz-cancel-btn" onClick={confirm.onCancel} disabled={disabled}>
            Cancel
          </button>
        </div>
      )}
      {items && items.length > 0 && (
        <div className="cz-cards" role="list">
          {items.map((it) => (
            <ItemCard key={`${it.item_id}-${it.name}`} item={it} disabled={disabled} onAdd={onAdd} />
          ))}
        </div>
      )}
      {role === "assistant" && !error && messageId && onFeedback && (
        <Feedback messageId={messageId} onFeedback={onFeedback} />
      )}
    </>
  );
}
