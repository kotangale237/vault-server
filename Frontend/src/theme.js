import { Badge, createTheme } from '@mantine/core';

// One brand blue, taken from the institute header, deep enough that white text
// on buttons meets accessibility contrast (about 6:1). Colour is kept for
// meaning elsewhere: green = fine, orange = needs a look, red = problem.
export const theme = createTheme({
  primaryColor: 'brand',
  primaryShade: 7,
  colors: {
    brand: [
      '#e8f4fd', '#cfe6fa', '#9dcbf5', '#68afef', '#3f98ea',
      '#2488e6', '#0b78d8', '#0a63b5', '#094f93', '#073c72',
    ],
  },
  defaultRadius: 'md',
  fontFamily: "system-ui, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif",
  headings: { fontWeight: '700' },
  components: {
    Table: { defaultProps: { verticalSpacing: 'sm', highlightOnHover: true } },
    // Show a badge's whole text (Mantine cuts long ones off with "..." and capitalises everything),
    // so "Needs confirmation" and "Rejected (possible breach)" are readable at a glance.
    Badge: Badge.extend({
      defaultProps: { radius: 'sm' },
      styles: {
        root: { maxWidth: 'none', overflow: 'visible' },
        label: { overflow: 'visible', textOverflow: 'clip', textTransform: 'none', fontWeight: 600 },
      },
    }),
    Modal: { defaultProps: { centered: true, overlayProps: { blur: 2 } } },
  },
});
