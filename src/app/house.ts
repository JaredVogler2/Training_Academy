import { returnToFrontDoor } from './journey';
import { navigate } from './navigation';
import { createStore, useStore } from './store';

/**
 * The house: the family's own home screen, when it was that which opened the game.
 *
 * A family may have a home screen on the kitchen wall (HOMEBASE is one) with a boat on it that sails here. This is
 * the way back. The home screen puts two things after the `#` of the address it opens: where it is itself, and a
 * number made up for this one trip. Nothing about a child is in either. What follows a `#` is never sent to a
 * server, and it is taken off the address as soon as it has been read.
 *
 * Opened that way, the game begins at its front door whoever played last (another child has come through the same
 * tab since), shows a picture of a house that leads back, and goes back by itself when nobody has touched it for a
 * while, so that a screen on a wall is not left standing at the game all night. Opened any other way, there is no
 * house, and nothing here does anything.
 *
 * The address of the house is always the one that was given: none is written in the game.
 */

export interface House {
  /** The page to go back to. */
  back: string;
  /** What the home screen knows its own trip by. It is handed back as it came. */
  trip: string;
}

export const HOUSE_KEY = 'training-academy.house';
/** How long nobody has to have touched the game before it goes back by itself. */
export const NOBODY_HERE_MS = 5 * 60_000;

const TRIP = /^[A-Za-z0-9_-]{8,64}$/;
/** Addresses inside a home, where a family trying the home screen out has no certificate to offer. */
const AT_HOME =
  /^(localhost|127(\.\d{1,3}){3}|10(\.\d{1,3}){3}|192\.168(\.\d{1,3}){2}|172\.(1[6-9]|2\d|3[01])(\.\d{1,3}){2}|[a-z0-9-]+(\.local)?)$/i;

/** The address as it will be used, or nothing if it is not one to send a child to. */
function safeAddress(given: string | null, own: string): string | null {
  if (given === null || given.length > 300) return null;
  let url: URL;
  try {
    url = new URL(given);
  } catch {
    return null;
  }
  const allowed =
    url.protocol === 'https:' || (url.protocol === 'http:' && AT_HOME.test(url.hostname));
  if (!allowed || url.username !== '' || url.password !== '' || url.origin === own) return null;
  return url.origin + url.pathname;
}

/** Read what a home screen put after the `#`. Anything not exactly as it should be is no house at all. */
export function readHouse(hash: string, own: string): House | null {
  const given = new URLSearchParams(hash.replace(/^#/, ''));
  const back = safeAddress(given.get('back'), own);
  const trip = given.get('trip') ?? '';
  return back !== null && TRIP.test(trip) ? { back, trip } : null;
}

function asHash(house: House): string {
  return new URLSearchParams({ back: house.back, trip: house.trip }).toString();
}

function remembered(): House | null {
  try {
    return readHouse(window.sessionStorage.getItem(HOUSE_KEY) ?? '', window.location.origin);
  } catch {
    return null;
  }
}

const house = createStore<House | null>(typeof window === 'undefined' ? null : remembered());

export function useHouse(): House | null {
  return useStore(house);
}

/** At start-up: if a home screen has just opened the game, remember the way back and begin at the front door. */
export function arriveFromHouse(): void {
  const given = readHouse(window.location.hash, window.location.origin);
  if (!given) return;
  house.set(given);
  try {
    // Kept for as long as the tab lives, so that a refresh in the middle of the game does not lose the way back.
    window.sessionStorage.setItem(HOUSE_KEY, asHash(given));
  } catch {
    // Not remembered beyond this page.
  }
  const { pathname, search } = window.location;
  window.history.replaceState(window.history.state, '', pathname + search);
  returnToFrontDoor();
  navigate({ name: 'home' }, { replace: true });
}

let leaving = false;

/** Go back to the house. Every answer has been saved as it was given, so there is nothing to finish first. */
export function goToHouse(): void {
  const to = house.get();
  if (!to || leaving) return;
  leaving = true;
  // The browser's own way back can bring this very page back as it was left: the house works again then.
  window.addEventListener('pageshow', () => (leaving = false), { once: true });
  window.location.replace(`${to.back}#${new URLSearchParams({ trip: to.trip }).toString()}`);
}

/** Call `gone` once nobody has touched the game for `NOBODY_HERE_MS`. Returns the way to stop watching. */
export function watchForNobody(gone: () => void): () => void {
  let last = Date.now();
  const here = () => {
    last = Date.now();
  };
  const signs = ['pointerdown', 'keydown', 'wheel'] as const;
  for (const sign of signs) window.addEventListener(sign, here, { passive: true, capture: true });
  const timer = window.setInterval(() => {
    if (Date.now() - last > NOBODY_HERE_MS) gone();
  }, 5_000);
  return () => {
    window.clearInterval(timer);
    for (const sign of signs) window.removeEventListener(sign, here, { capture: true });
  };
}
