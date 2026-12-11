'use client';

import React, { useId } from 'react';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { useTranslations } from '@/lib/i18n';

interface GenericListFormProps {
  items: string[];
  onChange: (items: string[]) => void;
  label?: string;
  placeholder?: string;
}

/**
 * Generic List Form Component
 *
 * Used for STRING_LIST type sections (like Skills).
 * Renders a textarea where items are separated by newlines.
 */
export const GenericListForm: React.FC<GenericListFormProps> = ({
  items,
  onChange,
  label,
  placeholder,
}) => {
  const { t } = useTranslations();
  const fieldId = useId();
  const finalLabel = label ?? t('builder.customSections.itemsLabel');
  const finalPlaceholder = placeholder ?? t('builder.customSections.itemsPlaceholder');

  const normalizedItems = React.useMemo(() => (items || []).join('\n'), [items]);
  const [draftValue, setDraftValue] = React.useState(normalizedItems);
  const emittedValueRef = React.useRef(normalizedItems);

  React.useEffect(() => {
    if (normalizedItems !== emittedValueRef.current) {
      emittedValueRef.current = normalizedItems;
      setDraftValue(normalizedItems);
    }
  }, [normalizedItems]);

  const handleChange = (value: string) => {
    setDraftValue(value);
    // Split by newlines, keep partially edited content in the draft textarea,
    // but only persist non-empty items to the resume data.
    const newItems = value.split('\n').filter((item) => item.trim() !== '');
    emittedValueRef.current = newItems.join('\n');
    onChange(newItems);
  };

  // Explicitly allow Enter key to create newlines
  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter') {
      e.stopPropagation();
    }
  };

  return (
    <div className="space-y-2">
      <Label htmlFor={fieldId}>{finalLabel}</Label>
      <p className="font-mono text-xs uppercase tracking-wider text-ink mb-2">
        {t('builder.additionalForm.instructions')}
      </p>
      <Textarea
        id={fieldId}
        value={draftValue}
        onChange={(e) => handleChange(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={finalPlaceholder}
        className="min-h-[150px]"
      />
    </div>
  );
};
