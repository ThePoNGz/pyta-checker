import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { LogOutputChannel } from 'vscode';
import type { LanguageClientOptions } from 'vscode-languageclient/node';
import { resetStub, state } from './vscodeStub';

// Externalised by vitest, so its own require('vscode') escapes the stub alias.
// The fake keeps the options createClient built so a test can read them back.
vi.mock('vscode-languageclient/node', () => ({
  TransportKind: { stdio: 0 },
  ExecuteCommandRequest: { type: {} },
  LanguageClient: class {
    constructor(
      readonly id: string,
      readonly name: string,
      readonly serverOptions: unknown,
      readonly clientOptions: LanguageClientOptions,
    ) {}
  },
}));

import { createClient } from '../../src/client';

function initializationOptions(): unknown {
  const client = createClient('python', '/ext', {} as LogOutputChannel) as unknown as {
    clientOptions: LanguageClientOptions;
  };
  return (client.clientOptions.initializationOptions as () => unknown)();
}

describe('createClient', () => {
  beforeEach(() => {
    resetStub();
  });

  it('asks the server for status notifications, which no other client gets', () => {
    expect(initializationOptions()).toEqual({
      runOnSave: true,
      runOnOpen: true,
      configPath: '',
      statusNotifications: true,
    });
  });

  it('still sends the settings as they are when the server starts', () => {
    state.values['pythonta.runOnSave'] = false;
    state.values['pythonta.configPath'] = 'course.pylintrc';

    expect(initializationOptions()).toEqual({
      runOnSave: false,
      runOnOpen: true,
      configPath: 'course.pylintrc',
      statusNotifications: true,
    });
  });
});
