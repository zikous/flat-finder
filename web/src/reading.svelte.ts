// Requests from the home page that the assistant is still reading, by search id. The home page starts the
// reading and opens the search at once; the search page shows it in progress and reloads when it is done.
import { api } from "./api";

export const reading = $state<Record<number, string>>({});
const running = new Map<number, Promise<unknown>>();

export function readBrief(id: number, request: string, onError: (error: unknown) => void | Promise<unknown>) {
    reading[id] = request;
    const done = api
        .readBrief(id, request)
        .catch(onError)
        .finally(() => {
            delete reading[id];
            running.delete(id);
        });
    running.set(id, done);
}

/** Resolves when the search's request has been read (at once if nothing is being read). */
export const readingDone = (id: number) => running.get(id) ?? Promise.resolve();
