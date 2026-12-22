import { TOLD_KEY } from './house';
import { createStore, useStore } from './store';

/**
 * A grown-up's yes to telling the family's home screen what was played, for one site. It is apart from `./house` so
 * that nobody downloads it who has not been in the grown-ups' area. (What is told is in `game/report.ts`.)
 */

/** The one site a grown-up has said may be told what was played, or `null`. Kept on the device, like the sound. */
function rememberedYes(): string | null {
  try {
    return window.localStorage.getItem(TOLD_KEY);
  } catch {
    return null;
  }
}

const told = createStore<string | null>(rememberedYes());

/** The site that is told what was played (`https://…`), or `null` when none is. */
export function useTold(): string | null {
  return useStore(told);
}

/** A grown-up says that a site may be told what was played, or, with `null`, that none may. */
export function allowTelling(site: string | null): void {
  try {
    if (site === null) window.localStorage.removeItem(TOLD_KEY);
    else window.localStorage.setItem(TOLD_KEY, site);
  } catch {
    // Storage is blocked or full: the yes could not be kept, so there is none.
  }
  told.set(rememberedYes());
}
