// Adds the Home page to the shell; the view itself is loaded when the page is first opened.

export function register(sdk) {
  sdk.points.contribute('core.pages', {
    id: 'home',
    title: 'Home',
    icon: { url: new URL('house.svg', import.meta.url).href },
    route: '/app/x/home',
    section: 'more',
    order: 50,
    load: () => import('./view.js').then((m) => m.createHomePage),
  });
}
