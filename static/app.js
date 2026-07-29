/* ============================================================
   app.js  –  QuickBite SPA
   Auth: X-Session-Token header (no JWT)
   Loaded with defer so all DOM elements exist before this runs.
   ============================================================ */

/* ── Global state ─────────────────────────────────────────── */
const STATE = {
  sessionToken:     localStorage.getItem('qb_session') || null,
  user:             JSON.parse(localStorage.getItem('qb_user') || 'null'),
  cart:             {},          // { itemId: { name, price, quantity, restaurantId } }
  cartRestaurantId: null,
  allRestaurants:   [],          // cache for admin selects
};

/* ── API helper ───────────────────────────────────────────── */
async function api(method, path, body = null) {
  const headers = { 'Content-Type': 'application/json' };
  if (STATE.sessionToken) headers['X-Session-Token'] = STATE.sessionToken;
  const opts = { method, headers };
  if (body) opts.body = JSON.stringify(body);
  const res = await fetch(path, opts);
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

/* ── Utilities ────────────────────────────────────────────── */
function toast(msg, ms = 3200) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.add('show');
  setTimeout(() => el.classList.remove('show'), ms);
}

function setMsg(id, text, isError = false) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = text;
  el.className = 'msg ' + (isError ? 'error' : 'success');
}

function esc(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function cuisineEmoji(c = '') {
  const m = { indian:'🍛', chinese:'🍜', pizza:'🍕', burger:'🍔',
              sushi:'🍣', italian:'🍝', mexican:'🌮', dessert:'🍰', cafe:'☕' };
  return m[c.toLowerCase()] || '🍽';
}

/* ── Page routing ─────────────────────────────────────────── */
function showPage(name) {
  // auth-page uses flex; user/admin use block via .page.active
  document.getElementById('auth-page').classList.toggle('active', name === 'auth');
  document.getElementById('user-page').classList.toggle('active', name === 'user');
  document.getElementById('admin-page').classList.toggle('active', name === 'admin');
}

/* ── Navbar ───────────────────────────────────────────────── */
function renderNavbar() {
  const el = document.getElementById('nav-right');
  if (!STATE.user) {
    el.innerHTML = '<span>Please sign in</span>';
    return;
  }
  el.innerHTML = `
    <span>Hi, <strong>${esc(STATE.user.name)}</strong>
      ${STATE.user.is_admin
        ? '<span style="background:#fff3;padding:2px 8px;border-radius:10px;font-size:.75rem;margin-left:4px;">ADMIN</span>'
        : ''}</span>
    <button class="btn btn-white btn-sm" onclick="doLogout()">Logout</button>`;
}

/* ── Auth tab switch ──────────────────────────────────────── */
function switchAuthTab(tab) {
  document.getElementById('signin-form').style.display   = tab === 'signin'   ? '' : 'none';
  document.getElementById('register-form').style.display = tab === 'register' ? '' : 'none';
  document.getElementById('tab-signin').classList.toggle('active',   tab === 'signin');
  document.getElementById('tab-register').classList.toggle('active', tab === 'register');
}

/* ── Sign In ──────────────────────────────────────────────── */
async function doSignIn(e) {
  e.preventDefault();
  const email    = document.getElementById('si-email').value.trim();
  const password = document.getElementById('si-password').value;
  setMsg('si-msg', 'Signing in…');
  try {
    const data = await api('POST', '/auth/login', { email, password });
    STATE.sessionToken = data.session_token;
    STATE.user         = data.user;
    localStorage.setItem('qb_session', STATE.sessionToken);
    localStorage.setItem('qb_user',    JSON.stringify(STATE.user));
    afterLogin();
  } catch (err) {
    setMsg('si-msg', err.message, true);
  }
}

/* ── Register ─────────────────────────────────────────────── */
async function doRegister(e) {
  e.preventDefault();
  const payload = {
    name:     document.getElementById('reg-name').value.trim(),
    email:    document.getElementById('reg-email').value.trim(),
    password: document.getElementById('reg-password').value,
    is_admin: document.getElementById('reg-role').value === 'admin',
  };
  setMsg('reg-msg', 'Creating account…');
  try {
    await api('POST', '/auth/register', payload);
    setMsg('reg-msg', 'Account created! Please sign in.');
    switchAuthTab('signin');
    document.getElementById('si-email').value = payload.email;
  } catch (err) {
    setMsg('reg-msg', err.message, true);
  }
}

/* ── Logout ───────────────────────────────────────────────── */
async function doLogout() {
  await api('POST', '/auth/logout').catch(() => {});
  STATE.sessionToken = null;
  STATE.user = null;
  STATE.cart = {};
  STATE.cartRestaurantId = null;
  localStorage.removeItem('qb_session');
  localStorage.removeItem('qb_user');
  renderNavbar();
  updateCartBar();
  showPage('auth');
}

/* ── After login routing ──────────────────────────────────── */
function afterLogin() {
  renderNavbar();
  if (STATE.user.is_admin) {
    showPage('admin');
    showAdminTab('restaurants');
    loadAdminRestaurants();
    loadAdminRestaurantOptions();
  } else {
    showPage('user');
    showUserTab('restaurants');
    loadRestaurants();
  }
}

/* ============================================================
   USER DASHBOARD
   ============================================================ */

function showUserTab(name) {
  document.querySelectorAll('#user-page .dash-tab').forEach((t, i) => {
    t.classList.toggle('active', i === (name === 'restaurants' ? 0 : 1));
  });
  document.getElementById('user-restaurants').classList.toggle('active', name === 'restaurants');
  document.getElementById('user-my-orders').classList.toggle('active',   name === 'my-orders');
  if (name === 'my-orders') loadMyOrders();
}

/* ── Restaurant search ────────────────────────────────────── */
let _searchTimer = null;
function debounceSearch() {
  clearTimeout(_searchTimer);
  _searchTimer = setTimeout(loadRestaurants, 350);
}

async function loadRestaurants() {
  const grid     = document.getElementById('restaurants-grid');
  grid.innerHTML = '<div class="spinner"></div>';

  const q        = document.getElementById('s-query').value.trim();
  const city     = document.getElementById('s-city').value.trim();
  const cuisine  = document.getElementById('s-cuisine').value.trim();
  const openOnly = document.getElementById('s-open').checked;

  const params = new URLSearchParams({ open_only: openOnly });
  if (q)       params.set('q', q);
  if (city)    params.set('city', city);
  if (cuisine) params.set('cuisine', cuisine);

  try {
    const list = await api('GET', `/restaurants/search?${params}`);
    if (!list.length) {
      grid.innerHTML = '<div class="empty"><span>🍽</span>No restaurants found.</div>';
      return;
    }
    grid.innerHTML = list.map(r => `
      <div class="card" onclick="openMenuModal_user('${r.id}')">
        <div class="card-img">${cuisineEmoji(r.cuisine)}</div>
        <div class="card-body">
          <h3>${esc(r.name)}</h3>
          <div class="meta">${esc(r.cuisine)} · ${esc(r.city)}</div>
          <div class="meta">${esc(r.address)}</div>
          <div class="card-footer">
            <span class="rating">★ ${r.rating.toFixed(1)}</span>
            <span class="badge ${r.is_open ? 'badge-green' : 'badge-red'}">
              ${r.is_open ? 'Open' : 'Closed'}
            </span>
          </div>
        </div>
      </div>`).join('');
  } catch (err) {
    grid.innerHTML = `<div class="empty"><span>⚠️</span>${esc(err.message)}</div>`;
  }
}

/* ── Menu modal (user view) ───────────────────────────────── */
async function openMenuModal_user(restaurantId) {
  const overlay  = document.getElementById('menu-modal-overlay');
  const body     = document.getElementById('menu-modal-body');
  const title    = document.getElementById('menu-modal-title');
  body.innerHTML = '<div class="spinner"></div>';
  overlay.classList.add('open');
  setMsg('order-msg', '');

  try {
    const r = await api('GET', `/restaurants/${restaurantId}`);
    title.textContent = `${r.name} — Menu`;

    if (!r.menu_items.length) {
      body.innerHTML = '<div class="empty"><span>📋</span>No menu items yet.</div>';
      return;
    }

    body.innerHTML = r.menu_items.map(item => {
      const qty = STATE.cart[item.id]?.quantity || 0;
      return `
        <div class="menu-item">
          <div class="menu-item-info">
            <h4>${esc(item.name)}</h4>
            <p>${esc(item.description || '')}</p>
          </div>
          <div class="menu-item-right">
            <span class="menu-item-price">₹${item.price.toFixed(0)}</span>
            ${item.is_available
              ? `<div class="qty-ctrl">
                   <button onclick="cartChange('${item.id}','${esc(item.name)}',${item.price},'${restaurantId}',-1)">−</button>
                   <span id="qty-${item.id}">${qty}</span>
                   <button onclick="cartChange('${item.id}','${esc(item.name)}',${item.price},'${restaurantId}',1)">+</button>
                 </div>`
              : `<span class="badge badge-red">Unavailable</span>`}
          </div>
        </div>`;
    }).join('');
  } catch (err) {
    body.innerHTML = `<div class="empty"><span>⚠️</span>${esc(err.message)}</div>`;
  }
}

function closeMenuModal(e) {
  if (e.target === document.getElementById('menu-modal-overlay'))
    document.getElementById('menu-modal-overlay').classList.remove('open');
}
function closeMenuModalDirect() {
  document.getElementById('menu-modal-overlay').classList.remove('open');
}

/* ── Cart ─────────────────────────────────────────────────── */
function cartChange(itemId, name, price, restaurantId, delta) {
  // Prevent mixing items from two different restaurants
  if (STATE.cartRestaurantId && STATE.cartRestaurantId !== restaurantId && delta > 0) {
    if (!confirm('Your cart has items from another restaurant. Clear and start fresh?')) return;
    STATE.cart = {};
  }
  if (delta > 0) STATE.cartRestaurantId = restaurantId;

  const current = STATE.cart[itemId]?.quantity || 0;
  const next    = Math.max(0, current + delta);
  if (next === 0) delete STATE.cart[itemId];
  else STATE.cart[itemId] = { name, price, quantity: next, restaurantId };
  if (!Object.keys(STATE.cart).length) STATE.cartRestaurantId = null;

  const el = document.getElementById(`qty-${itemId}`);
  if (el) el.textContent = next;
  updateCartBar();
}

function updateCartBar() {
  const bar   = document.getElementById('cart-bar');
  const info  = document.getElementById('cart-info');
  const items = Object.values(STATE.cart);
  if (!items.length) { bar.classList.remove('visible'); return; }
  const count = items.reduce((s, i) => s + i.quantity, 0);
  const total = items.reduce((s, i) => s + i.price * i.quantity, 0);
  info.textContent = `${count} item${count > 1 ? 's' : ''} · ₹${total.toFixed(0)}`;
  bar.classList.add('visible');
}

function openCartRestaurant() {
  if (STATE.cartRestaurantId) openMenuModal_user(STATE.cartRestaurantId);
}

/* ── Place Order ──────────────────────────────────────────── */
async function placeOrder() {
  const address = document.getElementById('order-address').value.trim();
  if (!address) { setMsg('order-msg', 'Please enter a delivery address.', true); return; }
  if (!Object.keys(STATE.cart).length) { setMsg('order-msg', 'Cart is empty.', true); return; }

  const items = Object.entries(STATE.cart).map(([item_id, v]) => ({ item_id, quantity: v.quantity }));
  setMsg('order-msg', 'Placing order…');
  try {
    const order = await api('POST', '/orders', {
      restaurant_id: STATE.cartRestaurantId,
      items,
      address,
    });
    STATE.cart = {};
    STATE.cartRestaurantId = null;
    updateCartBar();
    document.getElementById('order-address').value = '';
    setMsg('order-msg', `✅ Order placed! #${order.id.slice(0,8).toUpperCase()}`);
    toast('Order placed successfully! 🎉');
    setTimeout(closeMenuModalDirect, 2200);
  } catch (err) {
    setMsg('order-msg', err.message, true);
  }
}

/* ============================================================
   MY ORDERS
   ============================================================ */

async function loadMyOrders() {
  const el    = document.getElementById('orders-list');
  el.innerHTML = '<div class="spinner"></div>';
  try {
    const orders = await api('GET', '/orders');
    if (!orders.length) {
      el.innerHTML = '<div class="empty"><span>📦</span>No orders yet. Go place one!</div>';
      return;
    }
    el.innerHTML = orders.map(o => {
      let itemsText = '';
      try { itemsText = JSON.parse(o.items).map(i => `${i.name} × ${i.quantity}`).join(', '); }
      catch { itemsText = o.items; }
      const canCancel = ['pending', 'confirmed'].includes(o.status);
      const canPay    = o.status === 'pending';
      return `
        <div class="order-card">
          <div class="order-header">
            <h4>Order #${o.id.slice(0,8).toUpperCase()}</h4>
            <span class="status-badge status-${o.status}">${o.status.replace(/_/g,' ').toUpperCase()}</span>
          </div>
          <div class="order-items">${esc(itemsText)}</div>
          <div class="order-items">📍 ${esc(o.address)}</div>
          <div class="order-footer" style="margin-top:10px;">
            <span class="order-total">₹${o.total_amount.toFixed(0)}</span>
            <div style="display:flex;gap:8px;">
              ${canPay    ? `<button class="btn btn-green btn-sm" onclick="doPayOrder('${o.id}')">💳 Pay</button>` : ''}
              ${canCancel ? `<button class="btn btn-red   btn-sm" onclick="doCancelOrder('${o.id}')">Cancel</button>` : ''}
            </div>
          </div>
          <div class="msg" id="omsg-${o.id}"></div>
        </div>`;
    }).join('');
  } catch (err) {
    el.innerHTML = `<div class="empty"><span>⚠️</span>${esc(err.message)}</div>`;
  }
}

async function doCancelOrder(orderId) {
  if (!confirm('Cancel this order?')) return;
  try {
    await api('DELETE', `/orders/${orderId}`);
    toast('Order cancelled.');
    loadMyOrders();
  } catch (err) {
    const m = document.getElementById(`omsg-${orderId}`);
    if (m) { m.textContent = err.message; m.className = 'msg error'; }
    else toast('Error: ' + err.message);
  }
}

async function doPayOrder(orderId) {
  const method = prompt('Payment method:\nupi / card / netbanking / cod', 'upi');
  if (!method) return;
  try {
    const res = await api('POST', '/payments/initiate', {
      order_id: orderId,
      payment_method: method.trim().toLowerCase(),
    });
    toast(res.status === 'success' ? '✅ ' + res.message : '❌ ' + res.message);
    loadMyOrders();
  } catch (err) {
    toast('Payment error: ' + err.message);
  }
}

/* ============================================================
   ADMIN – RESTAURANTS
   ============================================================ */

function showAdminTab(name) {
  document.querySelectorAll('#admin-page .dash-tab').forEach((t, i) => {
    t.classList.toggle('active', i === (name === 'restaurants' ? 0 : 1));
  });
  document.getElementById('admin-restaurants').classList.toggle('active', name === 'restaurants');
  document.getElementById('admin-menu').classList.toggle('active',        name === 'menu');
  if (name === 'menu') { loadAdminRestaurantOptions(); loadAdminMenu(); }
}

async function loadAdminRestaurants() {
  const tbody    = document.getElementById('admin-rest-tbody');
  tbody.innerHTML = '<tr><td colspan="6"><div class="spinner"></div></td></tr>';
  try {
    const list = await api('GET', '/admin/restaurants');
    STATE.allRestaurants = list;
    if (!list.length) {
      tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;color:#aaa;">No restaurants yet.</td></tr>';
      return;
    }
    tbody.innerHTML = list.map(r => `
      <tr>
        <td><strong>${esc(r.name)}</strong></td>
        <td>${esc(r.cuisine)}</td>
        <td>${esc(r.city)}</td>
        <td>★ ${r.rating.toFixed(1)}</td>
        <td><span class="badge ${r.is_open ? 'badge-green' : 'badge-red'}">${r.is_open ? 'Open' : 'Closed'}</span></td>
        <td>
          <div class="act-btns">
            <button class="btn btn-orange btn-sm" onclick='editRestaurant(${JSON.stringify(r)})'>Edit</button>
            <button class="btn btn-red    btn-sm" onclick="deleteRestaurant('${r.id}','${esc(r.name)}')">Delete</button>
          </div>
        </td>
      </tr>`).join('');
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="6" style="color:#e53935;">${esc(err.message)}</td></tr>`;
  }
}

/* ── Restaurant modal ─────────────────────────────────────── */
function openRestaurantModal(r = null) {
  document.getElementById('rest-modal-title').textContent = r ? 'Edit Restaurant' : 'Add Restaurant';
  document.getElementById('rest-id').value      = r?.id       || '';
  document.getElementById('rest-name').value    = r?.name     || '';
  document.getElementById('rest-cuisine').value = r?.cuisine  || '';
  document.getElementById('rest-city').value    = r?.city     || '';
  document.getElementById('rest-address').value = r?.address  || '';
  document.getElementById('rest-lat').value     = r?.latitude  ?? '';
  document.getElementById('rest-lng').value     = r?.longitude ?? '';
  document.getElementById('rest-rating').value  = r?.rating   ?? 0;
  document.getElementById('rest-open').checked  = r ? r.is_open : true;
  setMsg('rest-msg', '');
  document.getElementById('rest-modal-overlay').classList.add('open');
}
function editRestaurant(r) { openRestaurantModal(r); }
function closeRestModal(e) {
  if (e.target === document.getElementById('rest-modal-overlay'))
    document.getElementById('rest-modal-overlay').classList.remove('open');
}
function closeRestModalDirect() {
  document.getElementById('rest-modal-overlay').classList.remove('open');
}

async function saveRestaurant(e) {
  e.preventDefault();
  const id      = document.getElementById('rest-id').value;
  const payload = {
    name:      document.getElementById('rest-name').value.trim(),
    cuisine:   document.getElementById('rest-cuisine').value.trim(),
    city:      document.getElementById('rest-city').value.trim(),
    address:   document.getElementById('rest-address').value.trim(),
    latitude:  parseFloat(document.getElementById('rest-lat').value)  || null,
    longitude: parseFloat(document.getElementById('rest-lng').value)  || null,
    rating:    parseFloat(document.getElementById('rest-rating').value) || 0,
    is_open:   document.getElementById('rest-open').checked,
  };
  setMsg('rest-msg', 'Saving…');
  try {
    if (id) await api('PUT',  `/admin/restaurants/${id}`, payload);
    else    await api('POST', '/admin/restaurants', payload);
    toast(id ? 'Restaurant updated ✅' : 'Restaurant added ✅');
    closeRestModalDirect();
    loadAdminRestaurants();
    loadAdminRestaurantOptions();
  } catch (err) {
    setMsg('rest-msg', err.message, true);
  }
}

async function deleteRestaurant(id, name) {
  if (!confirm(`Delete "${name}" and all its menu items? This cannot be undone.`)) return;
  try {
    await api('DELETE', `/admin/restaurants/${id}`);
    toast('Restaurant deleted.');
    loadAdminRestaurants();
    loadAdminRestaurantOptions();
  } catch (err) {
    toast('Error: ' + err.message);
  }
}

/* ============================================================
   ADMIN – MENU ITEMS
   ============================================================ */

async function loadAdminRestaurantOptions() {
  try {
    const list = STATE.allRestaurants.length
      ? STATE.allRestaurants
      : await api('GET', '/admin/restaurants');
    STATE.allRestaurants = list;
    const opts = list.map(r => `<option value="${r.id}">${esc(r.name)}</option>`).join('');
    document.getElementById('admin-menu-filter').innerHTML =
      '<option value="">— All Restaurants —</option>' + opts;
    document.getElementById('mi-restaurant').innerHTML =
      '<option value="">Select restaurant…</option>' + opts;
  } catch { /* silent */ }
}

async function loadAdminMenu() {
  const tbody    = document.getElementById('admin-menu-tbody');
  const filterId = document.getElementById('admin-menu-filter').value;
  tbody.innerHTML = '<tr><td colspan="5"><div class="spinner"></div></td></tr>';
  try {
    const list = await api('GET', '/admin/restaurants');
    STATE.allRestaurants = list;
    const rows = [];
    for (const r of list) {
      if (filterId && r.id !== filterId) continue;
      for (const item of r.menu_items) rows.push({ ...item, restaurantName: r.name });
    }
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:#aaa;">No items found.</td></tr>';
      return;
    }
    tbody.innerHTML = rows.map(item => `
      <tr>
        <td><strong>${esc(item.name)}</strong><br>
            <small style="color:#999;">${esc(item.description || '')}</small></td>
        <td>${esc(item.restaurantName)}</td>
        <td>₹${item.price.toFixed(0)}</td>
        <td><span class="badge ${item.is_available ? 'badge-green' : 'badge-red'}">${item.is_available ? 'Yes' : 'No'}</span></td>
        <td>
          <button class="btn btn-red btn-sm" onclick="deleteMenuItem('${item.id}','${esc(item.name)}')">Delete</button>
        </td>
      </tr>`).join('');
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="5" style="color:#e53935;">${esc(err.message)}</td></tr>`;
  }
}

function openMenuItemModal() {
  ['mi-name','mi-desc','mi-price'].forEach(id => document.getElementById(id).value = '');
  document.getElementById('mi-avail').checked = true;
  setMsg('mi-msg', '');
  const filterId = document.getElementById('admin-menu-filter').value;
  if (filterId) document.getElementById('mi-restaurant').value = filterId;
  document.getElementById('mi-modal-overlay').classList.add('open');
}
function closeMiModal(e) {
  if (e.target === document.getElementById('mi-modal-overlay'))
    document.getElementById('mi-modal-overlay').classList.remove('open');
}
function closeMiModalDirect() {
  document.getElementById('mi-modal-overlay').classList.remove('open');
}

async function saveMenuItem(e) {
  e.preventDefault();
  const restaurantId = document.getElementById('mi-restaurant').value;
  if (!restaurantId) { setMsg('mi-msg', 'Select a restaurant.', true); return; }
  const payload = {
    name:         document.getElementById('mi-name').value.trim(),
    description:  document.getElementById('mi-desc').value.trim() || null,
    price:        parseFloat(document.getElementById('mi-price').value),
    is_available: document.getElementById('mi-avail').checked,
  };
  setMsg('mi-msg', 'Saving…');
  try {
    await api('POST', `/admin/restaurants/${restaurantId}/menu`, payload);
    toast('Menu item added ✅');
    closeMiModalDirect();
    loadAdminMenu();
  } catch (err) {
    setMsg('mi-msg', err.message, true);
  }
}

async function deleteMenuItem(id, name) {
  if (!confirm(`Delete menu item "${name}"?`)) return;
  try {
    await api('DELETE', `/admin/menu/${id}`);
    toast('Menu item deleted.');
    loadAdminMenu();
  } catch (err) {
    toast('Error: ' + err.message);
  }
}

/* ============================================================
   BOOT  –  runs after defer, DOM is fully ready
   ============================================================ */
renderNavbar();
if (STATE.sessionToken && STATE.user) {
  afterLogin();         // resume existing session
} else {
  showPage('auth');     // show login screen
}
