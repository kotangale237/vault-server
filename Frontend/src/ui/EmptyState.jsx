import { Stack, Text, ThemeIcon } from '@mantine/core';

// A friendly "nothing here" with a hint about what to do next, instead of a bare line of grey text.
export default function EmptyState({ icon: Icon, title, children, action }) {
  return (
    <Stack align="center" gap="xs" py="xl" ta="center">
      {Icon && (
        <ThemeIcon variant="light" color="gray" size={48} radius="xl">
          <Icon size={26} aria-hidden="true" />
        </ThemeIcon>
      )}
      <Text fw={600}>{title}</Text>
      {children && <Text size="sm" c="dimmed" maw={420}>{children}</Text>}
      {action}
    </Stack>
  );
}
