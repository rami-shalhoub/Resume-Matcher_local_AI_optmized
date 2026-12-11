import { render, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { RichTextEditor } from '@/components/ui/rich-text-editor';

vi.mock('@/lib/i18n', () => ({ useTranslations: () => ({ t: (key: string) => key }) }));

// Regression: StarterKit (v3) already bundles the `link` and `underline`
// extensions, so adding them again as standalone extensions makes Tiptap warn
// "Duplicate extension names found: ['link', 'underline']". Rendering the editor
// must not produce that warning.
it('registers no duplicate tiptap extensions', () => {
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
  try {
    render(<RichTextEditor value="" onChange={() => {}} />);
    const duplicateWarnings = warn.mock.calls
      .flat()
      .filter((arg) => typeof arg === 'string' && arg.includes('Duplicate extension names'));
    expect(duplicateWarnings).toEqual([]);
  } finally {
    warn.mockRestore();
  }
});

it('preserves hard line breaks in description points', async () => {
  const onChange = vi.fn();
  const { container } = render(<RichTextEditor value="Line 1<br>Line 2" onChange={onChange} />);

  await waitFor(() => {
    expect(container.querySelector('.ProseMirror')).not.toBeNull();
  });

  expect(container.querySelector('.ProseMirror br')).not.toBeNull();
  expect(container.querySelector('.ProseMirror')?.textContent).toContain('Line 1');
  expect(container.querySelector('.ProseMirror')?.textContent).toContain('Line 2');
});
