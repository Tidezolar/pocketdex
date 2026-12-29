// Web Push helpers (service worker + PushManager subscription).

import { api } from './api.js';

export async function registerServiceWorker() {
  if (!('serviceWorker' in navigator)) return null;
  try {
    const registration = await navigator.serviceWorker.register('/sw.js', { scope: '/', updateViaCache: 'none' });
    registration.update().catch(() => {});
    return registration;
  } catch (error) {
    console.warn('service worker registration failed', error);
    return null;
  }
}

export function pushSupported() {
  return 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
}

export function urlBase64ToUint8Array(base64String) {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(base64);
  const output = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) output[i] = raw.charCodeAt(i);
  return output;
}

export async function currentPushSubscription() {
  if (!pushSupported()) return null;
  try {
    const reg = await navigator.serviceWorker.ready;
    if (!reg.pushManager) return null;
    return await reg.pushManager.getSubscription();
  } catch { return null; }
}

export async function enableWebPush() {
  if (!pushSupported()) throw new Error('当前浏览器不支持 Web Push（iOS 请先将页面添加到主屏幕）');
  if (!window.isSecureContext) throw new Error('Web Push 需要 HTTPS（或 localhost）访问');
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') throw new Error('未授予通知权限，请在系统或浏览器设置中允许通知后重试');
  const reg = await navigator.serviceWorker.ready;
  const { public_key: publicKey } = await api.vapidKey();
  let subscription = await reg.pushManager.getSubscription();
  if (!subscription) {
    subscription = await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(publicKey),
    });
  }
  await api.subscribePush(subscription.toJSON());
  return subscription;
}

export async function disableWebPush() {
  const subscription = await currentPushSubscription();
  if (!subscription) return false;
  try { await api.unsubscribePush(subscription.endpoint); } catch (error) { console.warn(error); }
  try { await subscription.unsubscribe(); } catch (error) { console.warn(error); }
  return true;
}