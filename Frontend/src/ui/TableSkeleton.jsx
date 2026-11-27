import { Skeleton, Stack } from '@mantine/core';

// Placeholder rows shown while a table loads, so the page keeps its shape instead of jumping.
export default function TableSkeleton({ rows = 6 }) {
  return (
    <Stack gap="xs" role="status" aria-label="Loading">
      <Skeleton height={34} radius="sm" />
      {Array.from({ length: rows }, (_, i) => <Skeleton key={i} height={28} radius="sm" />)}
    </Stack>
  );
}
