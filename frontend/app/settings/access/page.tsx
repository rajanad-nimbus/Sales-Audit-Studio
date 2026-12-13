'use client';

import { Fragment, useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { SkeletonRows } from '@/components/Feedback';
import { Alert, Card } from '@/components/ui';
import { useMe } from '@/components/MeProvider';
import { RoleAssignments } from '@/components/settings/RoleAssignments';
import { SettingsSection } from '@/components/settings/SettingsSection';

interface Matrix {
  roles: { key: string; label: string }[];
  screens: { key: string; path: string; label: string; group: string; roles: string[] }[];
  you: string;
}

export default function AccessPage() {
  const { me } = useMe();
  const [m, setM] = useState<Matrix | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api
      .get('/api/access/matrix')
      .then((r) => setM(r.data))
      .catch(() => setError('Could not load the access map.'));
  }, []);
  if (error) return <Alert tone="error">{error}</Alert>;
  if (!m) return <SkeletonRows rows={8} label="Loading access map" />;
  const groups = Array.from(new Set(m.screens.map((screen) => screen.group)));
  return (
    <>
      <SettingsSection
        title="Roles & access"
        description="Who can open each screen. The API enforces the same map, so a role without a screen cannot call its data either. Administrators can open everything and can act as another role from the user menu. Your role is highlighted."
      >
        <Alert tone="info">
          Assignable business roles are Finance, IT Admin, and Sales Auditor. Administrator access
          comes from Ontology Studio; Viewer is the default when no business role is assigned. Sales
          Auditors have access to all stores.
        </Alert>
        <Card flush>
          <div className="table-scroll">
            <table className="data-table access-matrix">
              <thead>
                <tr>
                  <th>Screen</th>
                  {m.roles.map((role) => (
                    <th key={role.key} className={`num ${role.key === m.you ? 'you' : ''}`}>
                      {role.label}
                      {role.key === m.you && (
                        <small className="act-sub" style={{ display: 'block' }}>
                          You
                        </small>
                      )}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {groups.map((group) => (
                  <Fragment key={group}>
                    <tr className="grp">
                      <td colSpan={m.roles.length + 1}>{group}</td>
                    </tr>
                    {m.screens
                      .filter((screen) => screen.group === group)
                      .map((screen) => (
                        <tr key={screen.key}>
                          <td className="font-medium">
                            {screen.label}
                            <small className="act-sub" style={{ display: 'block' }}>
                              {screen.path}
                            </small>
                          </td>
                          {m.roles.map((role) => {
                            const allowed = screen.roles.includes(role.key);
                            return (
                              <td
                                key={role.key}
                                className={`num ${role.key === m.you ? 'you' : ''}`}
                                aria-label={`${role.label}: ${allowed ? 'can open' : 'cannot open'} ${screen.label}`}
                              >
                                {allowed ? (
                                  <span className="ok">●</span>
                                ) : (
                                  <span className="no">–</span>
                                )}
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      </SettingsSection>
      {me?.role === 'admin' && <RoleAssignments />}
    </>
  );
}
