import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Award } from 'lucide-react';
import { api } from './api';
import { useAuth } from './auth';
import { milestoneText, takeNewMilestones } from './completion';
import { Notice } from './ui';

// On app load: one dismissible notice for badges earned since the last visit. Failures are ignored; it is only a nicety.
export function MilestoneToast() {
  const [text, setText] = useState('');
  const userId = useAuth().session?.user?.id;
  useEffect(() => {
    let stale = false;
    api.badges().then(({ badges, milestones }) => {
      if (stale) return; // checked first: taking the milestones records them as seen
      const fresh = takeNewMilestones(milestones, userId);
      if (fresh.length > 0) setText(milestoneText(fresh, badges));
    }, () => undefined);
    return () => { stale = true; };
  }, [userId]);
  if (!text) return null;
  return <div className="milestone-toast"><Notice kind="success" role="status" onDismiss={() => setText('')} dismissLabel="Dismiss new badge notice">
    <Award size={16} aria-hidden="true" /><span>{text}</span> <Link to="/progress">See badges</Link></Notice></div>;
}
