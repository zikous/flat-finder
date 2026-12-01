// One live connection to the server for the whole app. Screens subscribe to the event types they care about.
// EventSource reconnects by itself and sends Last-Event-ID, so the server replays anything missed.

type Listener = (data: any) => void;

const listeners = new Map<string, Set<Listener>>();
let source: EventSource | null = null;

function connect() {
    source = new EventSource("/api/events");
    for (const type of listeners.keys()) attach(type);
}

function attach(type: string) {
    source?.addEventListener(type, (event) => {
        const data = JSON.parse((event as MessageEvent).data);
        listeners.get(type)?.forEach((listener) => listener(data));
    });
}

/** Call `listener` for every event of `type`. Returns the function that stops listening. */
export function on(type: string, listener: Listener): () => void {
    if (!source) connect();
    if (!listeners.has(type)) {
        listeners.set(type, new Set());
        attach(type);
    }
    listeners.get(type)!.add(listener);
    return () => listeners.get(type)?.delete(listener);
}
