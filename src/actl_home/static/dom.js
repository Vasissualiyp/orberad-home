// A tiny element builder. Text only ever becomes text nodes.

const usable = (kid) => kid !== null && kid !== undefined && kid !== false;

/**
 * @param {string} tag
 * @param {Record<string, string|boolean|((e: Event) => void)>} [attrs] "on<event>" adds a listener;
 *   a boolean sets or leaves out the attribute; anything else is an attribute value.
 * @param {...(Node|string|null|false)} kids
 */
export function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (typeof value === 'function') node.addEventListener(name.slice(2), value);
    else if (typeof value === 'boolean') node.toggleAttribute(name, value);
    else node.setAttribute(name, value);
  }
  node.append(...kids.filter(usable));
  return node;
}

/** Replace the children of `node`. */
export function clear(node, ...kids) {
  node.replaceChildren(...kids.filter(usable));
}
