'use client';

/**
 * Users / Groups switch of the Users page (BACKLOG-4293). Links, as the
 * Submissions page's List / Board switch: the server page renders the section
 * the address names. Shown at every width.
 */

import Link from 'next/link';
import { SegmentedTabs } from '@keepr/ui';
import { GROUP_TEXT } from '@/lib/groups/texts';

export type UsersSection = 'users' | 'groups';

export function UsersSections({ section }: { section: UsersSection }) {
  return (
    <div className="md:max-w-xs" data-slot="users-sections">
      <SegmentedTabs
        fill
        ariaLabel={GROUP_TEXT.sections}
        value={section}
        items={[
          { value: 'users', label: 'Users', href: '/dashboard/users' },
          { value: 'groups', label: GROUP_TEXT.title, href: '/dashboard/users?tab=groups' },
        ]}
        renderLink={({ href, className, children, ...rest }) => (
          <Link href={href} className={className} aria-current={rest['aria-current']}>
            {children}
          </Link>
        )}
      />
    </div>
  );
}
