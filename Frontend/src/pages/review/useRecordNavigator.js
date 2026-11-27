import { useState } from 'react';

// Which change is open in the decision window, and how to step to the one before or after it.
// The order is the list as it was when the window was opened, so stepping stays predictable even as
// decided changes drop out of the list; changes that have since left the list are skipped.
export default function useRecordNavigator(rows) {
  const [reviewing, setReviewing] = useState(null);
  const [queue, setQueue] = useState([]);

  const open = (row) => {
    setQueue(rows.map((r) => r.id));
    setReviewing(row);
  };

  const target = (direction) => {
    if (!reviewing) return null;
    for (let i = queue.indexOf(reviewing.id) + direction; i >= 0 && i < queue.length; i += direction) {
      const row = rows.find((r) => r.id === queue[i]);
      if (row) return row;
    }
    return null;
  };

  const go = (direction) => {
    const row = target(direction);
    if (row) setReviewing(row);
  };

  return {
    reviewing,
    open,
    close: () => setReviewing(null),
    nav: reviewing ? {
      go,
      hasPrev: !!target(-1),
      hasNext: !!target(1),
      index: queue.indexOf(reviewing.id) + 1,
      total: queue.length,
    } : null,
  };
}
