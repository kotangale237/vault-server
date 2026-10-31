import { Box, Group, Tabs } from '@mantine/core';

export const TIER_COLORS = ['red', 'yellow', 'blue', 'grape', 'teal', 'orange', 'cyan', 'lime'];
export const tierColor = (tier) => TIER_COLORS[tier.order % TIER_COLORS.length];

export default function TierTabs({ tiers, activeTierId, onChange, rightSection, searchSection }) {
  if (!tiers || tiers.length === 0) return null;

  return (
    <Group justify="space-between" mb="lg" wrap="nowrap" align="center">
      <Group gap="md" wrap="nowrap" align="center">
        <Tabs value={String(activeTierId)} onChange={(value) => value && onChange(Number(value))} keepMounted={false}>
          <Tabs.List>
            {tiers.map((tier) => (
              <Tabs.Tab
                key={tier.id}
                value={String(tier.id)}
                leftSection={(
                  <Box
                    w={8}
                    h={8}
                    style={{
                      borderRadius: '50%',
                      backgroundColor: `var(--mantine-color-${tierColor(tier)}-6)`,
                      flexShrink: 0,
                    }}
                  />
                )}
              >
                {tier.name}
              </Tabs.Tab>
            ))}
          </Tabs.List>
        </Tabs>
        {rightSection}
      </Group>
      {searchSection}
    </Group>
  );
}
