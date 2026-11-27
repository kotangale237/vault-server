// Props that make a table row open from the keyboard (Tab to it, Enter or Space) as well as the mouse.
export const rowProps = (open, label) => ({
  tabIndex: 0,
  role: 'button',
  'aria-label': label,
  style: { cursor: 'pointer' },
  onClick: open,
  onKeyDown: (event) => {
    if (event.target !== event.currentTarget) return;
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      open();
    }
  },
});
