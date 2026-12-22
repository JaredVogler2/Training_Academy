import { getRepository, now } from '@/game/services';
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
 *
 * What was played may go home too, if a grown-up has said so for that house in the grown-ups' area. Anyone can make
 * a link that opens the game with an address in it, so an address is never enough: until a grown-up has said yes to
 * this very one, all that goes back is the number it came with.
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

const TRIP = /^[\w-]{8,64}$/;
/** Addresses inside a home, where a family trying the home screen out has no certificate to offer. */
const AT_HOME =
  /^(localhost|(127|10|192\.168|172\.(1[6-9]|2\d|3[01]))(\.\d+)+|[a-z0-9-]+(\.local)?)$/;

/**
 * Read what a home screen put after the `#`. Anything that is not an address to send a child to is no house at all.
 * Only the page is kept of the address: what else was in it is dropped.
 */
export function readHouse(hash: string, own: string): House | null {
  const given = new URLSearchParams(hash.slice(1));
  const trip = given.get('trip') ?? '';
  let url: URL;
  try {
    url = new URL(given.get('back') ?? '');
  } catch {
    return null;
  }
  const { protocol, hostname, origin, pathname } = url;
  const safe = protocol === 'https:' || (protocol === 'http:' && AT_HOME.test(hostname));
  return safe && origin !== own && hash.length < 600 && TRIP.test(trip)
    ? { back: origin + pathname, trip }
    : null;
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
    window.sessionStorage.setItem(HOUSE_KEY, window.location.hash);
  } catch {
    // Not remembered beyond this page.
  }
  const { pathname, search } = window.location;
  window.history.replaceState(window.history.state, '', pathname + search);
  returnToFrontDoor();
  navigate({ name: 'home' }, { replace: true });
}

/** Where the one site that may be told what was played is remembered (`./telling`). */
export const TOLD_KEY = 'training-academy.house.told';

/** The site a house is on: what a grown-up says yes to. */
export const siteOf = (house: House): string => new URL(house.back).origin;

/** What was played, as it travels, if this house may be told. Fetched only then: hardly anyone needs it. */
async function whatToTell(to: House): Promise<string | null> {
  try {
    if (window.localStorage.getItem(TOLD_KEY) !== siteOf(to)) return null;
    const { addUp } = await import('@/game/report');
    return await addUp(await getRepository(), now());
  } catch {
    return null;
  }
}

/**
 * Go back to the house. Every answer has been saved as it was given, so there is nothing to finish first, and to ask
 * twice is to ask once.
 */
export async function goToHouse(): Promise<void> {
  const to = house.get();
  if (!to) return;
  const home = new URLSearchParams({ trip: to.trip });
  const played = await whatToTell(to);
  if (played !== null) home.set('played', played);
  window.location.replace(`${to.back}#${home.toString()}`);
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
