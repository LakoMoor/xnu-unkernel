// SPDX-License-Identifier: BSD-2-Clause
(() => {
  const button = document.querySelector('#boot');
  const status = document.querySelector('#status');
  const container = document.querySelector('#terminal');
  if (typeof WebAssembly.Suspending !== 'function' || typeof WebAssembly.promising !== 'function') {
    status.textContent = 'This browser needs WebAssembly JSPI support. Try Chrome or Edge.';
    return;
  }
  if (!window.Terminal || !window.FitAddon) {
    status.textContent = 'The terminal files could not be loaded.';
    return;
  }

  const terminal = new Terminal({
    theme: { background: '#0b0c0e', foreground: '#e9e8e3' },
    fontFamily: '"JetBrains Mono", ui-monospace, monospace',
    fontSize: 14,
    cursorBlink: true,
  });
  const fit = new FitAddon.FitAddon();
  terminal.loadAddon(fit);
  terminal.open(container);
  new ResizeObserver(() => fit.fit()).observe(container);
  document.fonts.ready.then(() => fit.fit());

  let worker;
  const encoder = new TextEncoder();
  terminal.onData((text) => {
    if (!worker) return;
    const data = encoder.encode(text);
    worker.postMessage({ type: 'input', data }, [data.buffer]);
  });

  function stop(message) {
    worker.terminate();
    worker = undefined;
    status.textContent = message;
  }

  button.disabled = false;
  button.addEventListener('click', () => {
    worker?.terminate();
    terminal.reset();
    terminal.focus();
    button.textContent = 'Restart';
    status.textContent = 'Loading kernel and root filesystem…';
    worker = new Worker(new URL('./worker.mjs', location.href), { type: 'module' });
    worker.onmessage = ({ data: message }) => {
      if (message.type === 'output') terminal.write(message.data);
      else if (message.type === 'status') status.textContent = message.text;
      else if (message.type === 'log') terminal.writeln(message.text);
      else if (message.type === 'exit') stop(`XNU exited with status ${message.code}`);
      else if (message.type === 'error') stop(message.text);
    };
    worker.onerror = (error) => stop(error.message || 'The XNU worker could not start.');
    worker.postMessage({ type: 'boot' });
  });
})();
