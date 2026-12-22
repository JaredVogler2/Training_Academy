import { Suspense, useEffect, useRef, useState } from 'react';
import { WORLDS, worldById } from '@/game/worlds';
import { placeOf } from '@/render/extents';
import { spriteFile } from '@/render/spriteFiles';
import { ErrorBoundary } from './ErrorBoundary';
import { Home } from './Home';
import { TopBar } from './TopBar';
import { Loading, NotFound, Trouble } from './Trouble';
import { lazyView } from './chunks';
import { mark } from './diagnostics';
import { goToHouse, useHouse, watchForNobody } from './house';
import { useRoute } from './navigation';
import { toPath, type Route } from './router';
import { pageTitle, ui } from './strings';
import styles from './App.module.css';

// Each of these is its own chunk, fetched the first time it is needed.
const WorldView = lazyView('world', () => import('@/game/world/WorldView'));
const LessonView = lazyView('lesson', () => import('@/game/lesson/LessonView'));
const GrownUps = lazyView('grown-ups', () => import('@/parent/GrownUps'));
const HowToPlay = lazyView('how-to', () => import('@/game/howto/HowToPlay'));
const MusicRoom = lazyView('music-room', () => import('@/game/worlds/music-lab/Room'));
const Portfolio = lazyView('portfolio', () => import('@/game/worlds/inventor-island/Portfolio'));
const StoryRoom = lazyView('story-room', () => import('@/game/worlds/explorer-harbor/StoryRoom'));
const Studio = lazyView('studio', () => import('@/render/hub3d/Studio'));
const GuideSheet = lazyView('guide-sheet', () => import('@/ui/GuideSheet'));

function titleOf(route: Route): string {
  switch (route.name) {
    case 'home':
      return pageTitle();
    case 'world':
    case 'play':
    case 'room':
      return pageTitle(worldById(route.world).name);
    case 'how-to':
      return pageTitle(ui.howToPlay);
    case 'grown-ups':
      return pageTitle(ui.grownUps);
    case 'studio':
      return pageTitle('Studio');
    case 'not-found':
      return pageTitle(ui.notFoundTitle);
  }
}

function RouteView({ route }: { route: Route }) {
  switch (route.name) {
    case 'home':
      return <Home />;
    case 'world':
      return <WorldView world={route.world} />;
    case 'play':
      return <LessonView world={route.world} lessonId={route.lessonId} />;
    case 'room':
      // The route table says which worlds have one: the Music Lab's is for playing, Inventor Island's for
      // looking, Explorer Harbor's for making up a story.
      if (route.world === 'inventor-island') return <Portfolio />;
      return route.world === 'explorer-harbor' ? <StoryRoom /> : <MusicRoom />;
    case 'how-to':
      return <HowToPlay />;
    case 'grown-ups':
      return <GrownUps />;
    case 'studio':
      return null;
    case 'not-found':
      return <NotFound />;
  }
}

export function App() {
  const route = useRoute();
  const path = toPath(route);
  const world = 'world' in route ? worldById(route.world) : null;
  const setting = route.name === 'how-to' ? 'academy' : world ? placeOf(world.id) : null;
  const scenery = setting && route.name !== 'world' ? spriteFile(setting) : null;
  const main = useRef<HTMLElement>(null);
  const firstRender = useRef(true);
  const [announcement, setAnnouncement] = useState('');
  const fromHouse = useHouse() !== null;

  useEffect(() => {
    mark('shell-ready');
  }, []);

  // Opened from a family's home screen, and nobody is here any more: go back to it.
  useEffect(() => (fromHouse ? watchForNobody(() => void goToHouse()) : undefined), [fromHouse]);

  // After a navigation: name the page, tell assistive technology, and move focus to the new content.
  useEffect(() => {
    const title = titleOf(route);
    document.title = title;
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    setAnnouncement(title);
    main.current?.focus({ preventScroll: true });
    // `route` is identified by `path`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path]);

  // The studio is a workbench, not a page of the game: it stands alone, without the shell around it.
  if (route.name === 'studio') {
    return (
      <Suspense fallback={null}>
        {route.view === 'guide' ? <GuideSheet /> : <Studio view={route.view} />}
      </Suspense>
    );
  }

  return (
    <div className={styles.app} data-route={route.name} data-role={world?.role}>
      {scenery && (
        <div className={styles.scenery} aria-hidden="true">
          <img
            src={scenery.url}
            alt=""
            width={scenery.width}
            height={scenery.height}
            decoding="async"
            draggable={false}
          />
        </div>
      )}
      <a
        className={styles.skip}
        href="#main"
        onClick={(event) => {
          event.preventDefault();
          main.current?.focus();
        }}
      >
        {ui.skipToContent}
      </a>
      {/* An activity has the whole screen: its own bar has the way home, and pause has the two switches. A room
          to play in has it too, and so has "how to play", which is made like an activity. */}
      {route.name !== 'play' && route.name !== 'room' && route.name !== 'how-to' && (
        <TopBar route={route} />
      )}
      <main id="main" ref={main} tabIndex={-1} className={styles.main}>
        <ErrorBoundary
          resetKey={path}
          fallback={(error, retry) => <Trouble error={error} retry={retry} />}
        >
          <Suspense fallback={<Loading />}>
            {/* Keyed by address: each page arrives softly, and none inherits another's state. */}
            <div key={path} className={styles.view}>
              <RouteView route={route} />
            </div>
          </Suspense>
        </ErrorBoundary>
      </main>
      <div className="sr-only" role="status" aria-live="polite">
        {announcement}
      </div>
    </div>
  );
}

/** Every world is known up front, so a mistyped world id is a 404 rather than a blank page. */
export const KNOWN_WORLD_COUNT = WORLDS.length;
