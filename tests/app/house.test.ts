// @vitest-environment happy-dom

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BEGUN_KEY } from '@/app/journey';

/**
 * The way back to a family's own home screen. What it is given comes from an address, which anyone can write, so
 * most of this is about what is turned away.
 */

const OWN = 'https://academy.example';
const TRIP = '0b6f3c1e-9d52-4f0e-8a51-3f0c2d1b7a90';
const from = (back: string, trip = TRIP) => `#${new URLSearchParams({ back, trip }).toString()}`;

describe('what a home screen says when it opens the game', () => {
  it('is where it is, and the number of the trip', async () => {
    const { readHouse } = await import('@/app/house');
    expect(readHouse(from('https://home.example/wall'), OWN)).toEqual({
      back: 'https://home.example/wall',
      trip: TRIP,
    });
  });

  it('may be a plain address inside the home, while a family is trying it out', async () => {
    const { readHouse } = await import('@/app/house');
    for (const host of [
      'localhost:5173',
      '127.0.0.1:5173',
      '10.0.0.7:4173',
      '192.168.1.20:4173',
      '172.20.0.3',
      'kitchen.local:4173',
      'homebase:4173',
    ]) {
      expect(readHouse(from(`http://${host}/wall`), OWN)?.back, host).toBe(`http://${host}/wall`);
    }
  });

  it.each([
    ['no address', '#trip=' + TRIP],
    ['no trip', '#back=https%3A%2F%2Fhome.example%2Fwall'],
    ['a trip that is not a plain number or word', from('https://home.example/wall', 'a b<c>')],
    ['something that is not an address', from('the kitchen')],
    ['a script', from('javascript:alert(1)')],
    ['a file', from('file:///etc/hosts')],
    ['a public address that is not secure', from('http://home.example/wall')],
    ['a public address made to look like one at home', from('http://192.168.1.20.example/wall')],
    ['a name and password', from('https://me:secret@home.example/wall')],
    ['the game itself', from(`${OWN}/`)],
    ['an address longer than any home screen’s', from(`https://home.example/${'a'.repeat(400)}`)],
    ['nothing at all', ''],
  ])('is no house when it is %s', async (_, hash) => {
    const { readHouse } = await import('@/app/house');
    expect(readHouse(hash, OWN)).toBeNull();
  });

  it('keeps only the page: nothing else that was in the address goes back with the child', async () => {
    const { readHouse } = await import('@/app/house');
    expect(readHouse(from('https://home.example/wall?who=me#there'), OWN)?.back).toBe(
      'https://home.example/wall',
    );
  });
});

describe('arriving from the house', () => {
  beforeEach(() => {
    vi.resetModules();
    window.sessionStorage.clear();
  });
  afterEach(() => {
    window.history.replaceState(null, '', '/');
    vi.useRealTimers();
  });

  it('begins at the front door whoever played last, and leaves nothing in the address', async () => {
    window.sessionStorage.setItem(BEGUN_KEY, '1');
    window.history.replaceState(null, '', `/world/robot-ridge${from('https://home.example/wall')}`);
    const { arriveFromHouse, HOUSE_KEY } = await import('@/app/house');
    const { hasBegun } = await import('@/app/journey');
    expect(hasBegun()).toBe(true);
    arriveFromHouse();
    expect(hasBegun()).toBe(false);
    expect(window.location.pathname + window.location.hash).toBe('/');
    expect(window.sessionStorage.getItem(HOUSE_KEY)).toContain('home.example');
  });

  it('changes nothing when the game was opened any other way', async () => {
    window.sessionStorage.setItem(BEGUN_KEY, '1');
    window.history.replaceState(null, '', '/world/robot-ridge');
    const { arriveFromHouse, HOUSE_KEY } = await import('@/app/house');
    const { hasBegun } = await import('@/app/journey');
    arriveFromHouse();
    expect(hasBegun()).toBe(true);
    expect(window.location.pathname).toBe('/world/robot-ridge');
    expect(window.sessionStorage.getItem(HOUSE_KEY)).toBeNull();
  });

  it('notices when nobody has touched the game for five minutes, and not before', async () => {
    vi.useFakeTimers();
    const { watchForNobody } = await import('@/app/house');
    const gone = vi.fn();
    const stop = watchForNobody(gone);
    vi.advanceTimersByTime(4 * 60_000);
    window.dispatchEvent(new Event('pointerdown'));
    vi.advanceTimersByTime(4 * 60_000);
    expect(gone).not.toHaveBeenCalled();
    vi.advanceTimersByTime(70_000);
    expect(gone).toHaveBeenCalled();
    stop();
    gone.mockClear();
    vi.advanceTimersByTime(20 * 60_000);
    expect(gone).not.toHaveBeenCalled();
  });
});
