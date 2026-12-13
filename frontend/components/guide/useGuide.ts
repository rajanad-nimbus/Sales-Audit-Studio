'use client';

import { useMemo } from 'react';
import { screenFor, useMe } from '@/components/MeProvider';
import { HELP_WORKFLOWS } from '@/lib/help';
import { GUIDE_SCENARIOS } from '@/lib/help-scenarios';
import { groupTopics } from '@/lib/help-routes';

/** Everything in the guide the signed-in user may open. Content follows screen access. */
export function useGuide() {
  const { me } = useMe();
  return useMemo(() => {
    const canOpen = (path: string) => !!screenFor(me?.screens, path.split('#')[0])?.allowed;
    const groups = groupTopics(me?.screens);
    return {
      loaded: me !== undefined,
      screens: me?.screens,
      canOpen,
      groups,
      topics: groups.flatMap((group) => group.topics),
      workflows: HELP_WORKFLOWS.filter((workflow) =>
        workflow.steps.every((step) => canOpen(step.path))
      ),
      scenarios: GUIDE_SCENARIOS.filter((scenario) => scenario.paths.some(canOpen)),
      labelFor: (path: string) => screenFor(me?.screens, path.split('#')[0])?.label,
    };
  }, [me]);
}
