import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MOST_SITTINGS, addUp, whatWasPlayed } from '@/game/report';
import type { Repository } from '@/storage';
import {
  DAY_MS,
  T0,
  answerCorrectly,
  hintThenAnswer,
  newSession,
  play,
  sampleLesson,
  type Player,
} from '../helpers/content';
import { freshBackend, repositoryOn } from '../helpers/storage';

/**
 * What a family's own home screen may be told. The promise to a grown-up is in the words beside the switch: which
 * activities, when, finished or not, how many answers alone and with help. Never a nickname, an answer, or whether
 * one was right.
 */

let repository: Repository;
let today = T0;
const told = () => whatWasPlayed(repository, today);

const lesson = sampleLesson();

async function played(
  profileId: string,
  id: string,
  options: { at?: number; player?: Player; maxMoves?: number } = {},
): Promise<number> {
  const at = options.at ?? T0;
  const { session, attempts } = play(
    lesson,
    { ...newSession(lesson, 7, id, at), profileId },
    options.player ?? answerCorrectly,
    { now: at, ...(options.maxMoves === undefined ? {} : { maxMoves: options.maxMoves }) },
  );
  for (const attempt of attempts) await repository.saveProgress(session, { ...attempt, profileId });
  await repository.saveProgress(session);
  return attempts.length;
}

beforeEach(async () => {
  today = T0 + DAY_MS;
  repository = await repositoryOn(freshBackend('memory'));
});

describe('what the home screen is told', () => {
  it('is a small total for each sitting, under the picture and the made-up id, and nothing more', async () => {
    const robin = await repository.createProfile({ name: 'Robin', avatar: 'leaf' });
    await repository.createProfile({ name: 'Nobody Yet', avatar: 'moon' });
    const alone = await played(robin.id, 'alone');
    const helped = await played(robin.id, 'helped', { at: T0 + 60_000, player: hintThenAnswer });

    const report = await told();
    expect(report).toEqual({
      v: 1,
      // Somebody who has played nothing is not mentioned.
      players: [
        {
          id: robin.id,
          picture: 'leaf',
          sittings: [
            ['alone', lesson.id, T0, 1, alone, 0],
            ['helped', lesson.id, T0 + 60_000, 1, helped, helped],
          ],
        },
      ],
    });
    expect(JSON.stringify(report)).not.toMatch(/robin|nobody yet|correct/i);
  });

  it('says of a sitting left half-way that it is not finished', async () => {
    const robin = await repository.createProfile({ name: 'Robin', avatar: 'leaf' });
    await played(robin.id, 'half', { maxMoves: 2 });
    expect((await told()).players[0]?.sittings[0]?.[3]).toBe(0);
  });

  it('goes back two weeks, by when each was last played', async () => {
    const robin = await repository.createProfile({ name: 'Robin', avatar: 'leaf' });
    await played(robin.id, 'old');
    await played(robin.id, 'new', { at: T0 + 10 * DAY_MS });
    today = T0 + 20 * DAY_MS;
    expect((await told()).players[0]?.sittings.map(([id]) => id)).toEqual(['new']);
    today = T0 + 40 * DAY_MS;
    expect((await told()).players).toEqual([]);
  });

  it('is kept short enough to travel in an address, however much was played: the newest are told', async () => {
    const [one, two] = [
      await repository.createProfile({ name: 'One', avatar: 'sun' }),
      await repository.createProfile({ name: 'Two', avatar: 'star' }),
    ];
    for (let index = 0; index < 80; index++) {
      const at = T0 + index * 60_000;
      await repository.saveProgress({
        ...newSession(lesson, 7, `one-${index}`, at),
        profileId: one.id,
      });
      await repository.saveProgress({
        ...newSession(lesson, 7, `two-${index}`, at),
        profileId: two.id,
      });
    }
    const { players } = await told();
    const ids = players.flatMap((player) => player.sittings.map(([id]) => id));
    expect(ids).toHaveLength(MOST_SITTINGS);
    expect(ids).toContain('one-79');
    expect(ids).toContain('two-79');
    expect(ids).not.toContain('one-0');
  });

  it('keeps a child waiting a moment and no longer', async () => {
    vi.useFakeTimers();
    const slow = { listProfiles: () => new Promise(() => {}) } as unknown as Repository;
    const waiting = addUp(slow, today);
    await vi.advanceTimersByTimeAsync(2000);
    expect(await waiting).toBeNull();
    vi.useRealTimers();
    expect(await addUp(repository, today)).toBe('{"v":1,"players":[]}');
  });
});
