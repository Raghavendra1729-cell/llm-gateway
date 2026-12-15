export const curlExample = () =>
  `curl ${window.location.origin}/v1/chat/completions -H "Authorization: Bearer $GATEWAY_KEY" -H "Content-Type: application/json" -d '{"model":"mock","messages":[{"role":"user","content":"hi"}]}'`;
