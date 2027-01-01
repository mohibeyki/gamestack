const deleted = (name: string) => `This deletes your synced ${name} games, playtime and achievements. It also removes library cards that no other store has and that you have not changed.`
  + (name === 'Nintendo' ? ' Nintendo playtime older than about 12 months cannot be restored.' : '');

export const confirmPurge = (action: 'Disconnect' | 'Unlink', name: string) => window.confirm(`${action} ${name}? ${deleted(name)}`);

export const replaceHint = (name: string) => `If you connect a different ${name} account, it replaces the old account's data.`;
