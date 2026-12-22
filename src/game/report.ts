import type { Attempt, AvatarId, LessonSession } from '@/engine';
import type { Repository } from '@/storage';

/**
 * What was played lately, as the family's own home screen may be told it (see `app/house.ts`, which is what asks,
 * and only where a grown-up has said it may).
 *
 * For each player: the made-up id the game knows them by, their picture, and one small total for each of their
 * latest sittings. Their nickname is not in it, nor what they answered, nor whether it was right, nor how long
 * anything took. It goes with the screen as it changes from the game to the home screen, so it is kept short: the
 * last two weeks, newest first, and no more than `MOST_SITTINGS` for everyone together. The same sittings are told
 * each time, and the home screen knows them by their ids.
 *
 * The shape is agreed with the home screen: `v` changes if it ever does.
 */

const DAY_MS = 24 * 60 * 60 * 1000;
export const REPORT_DAYS = 14;
export const MOST_SITTINGS = 120;

/** Sitting id, activity id, when it began, whether it was finished (1 or 0), answers given, and how many with help. */
export type SittingTold = [string, string, number, 0 | 1, number, number];

export interface Report {
  v: 1;
  players: { id: string; picture: AvatarId; sittings: SittingTold[] }[];
}

/** Help of any kind: a hint shown first, a grown-up, or another try once the first was not it. */
function wasHelped({
  tryIndex,
  hintLevel,
  assistance,
}: Pick<Attempt, 'tryIndex' | 'hintLevel' | 'assistance'>): boolean {
  return tryIndex > 0 || hintLevel > 0 || assistance !== 'none';
}

function told(session: LessonSession, answers: readonly Attempt[]): SittingTold {
  const helped = answers.filter(wasHelped).length;
  return [
    session.id,
    session.lessonId,
    session.startedAt,
    session.status === 'completed' ? 1 : 0,
    answers.length,
    helped,
  ];
}

/** What everyone on this device has played in the last two weeks. Players who have played nothing are left out. */
export async function whatWasPlayed(repository: Repository, now: number): Promise<Report> {
  const since = now - REPORT_DAYS * DAY_MS;
  const everyone = await Promise.all(
    (await repository.listProfiles()).map(async (player) => ({
      player,
      // By when it was last played, so that one begun long ago and finished today is told of.
      sessions: (await repository.listSessions(player.id)).filter(
        (session) => session.updatedAt >= since,
      ),
    })),
  );
  const newest = new Set(
    everyone
      .flatMap(({ sessions }) => sessions)
      .sort((a, b) => b.updatedAt - a.updatedAt)
      .slice(0, MOST_SITTINGS)
      .map((session) => session.id),
  );
  const players: Report['players'] = [];
  for (const { player, sessions } of everyone) {
    const chosen = sessions.filter((session) => newest.has(session.id));
    if (chosen.length === 0) continue;
    const answers = new Map<string, Attempt[]>(chosen.map((session) => [session.id, []]));
    for (const attempt of await repository.listAttempts(player.id)) {
      answers.get(attempt.sessionId)?.push(attempt);
    }
    players.push({
      id: player.id,
      picture: player.avatar,
      sittings: chosen.map((session) => told(session, answers.get(session.id) ?? [])),
    });
  }
  return { v: 1, players };
}

/** A child who has tapped the house does not wait longer than this for what was played to be added up. */
const ADDING_UP_MS = 1500;

/** What was played lately, as it travels in an address, or `null` if it could not be read in time. */
export async function addUp(repository: Repository, now: number): Promise<string | null> {
  const tooLong = new Promise<null>((resolve) => {
    setTimeout(() => resolve(null), ADDING_UP_MS);
  });
  const report = await Promise.race([whatWasPlayed(repository, now), tooLong]);
  return report && JSON.stringify(report);
}
