const app = document.getElementById('app');
const sessionInfo = document.getElementById('sessionInfo');
const loginTemplate = document.getElementById('loginTemplate');

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.message || 'เกิดข้อผิดพลาด');
  }
  return data;
}

function roleLabel(role) {
  if (role === 'super_admin') return 'ผู้ดูแลระบบหลัก';
  if (role === 'club_admin') return 'แอดมินชุมนุม';
  return 'นักเรียน';
}

function setMessage(el, text, type = 'notice') {
  el.textContent = text;
  el.className = type;
}

function logoutButton() {
  return '<button id="logoutBtn" class="ghost">ออกจากระบบ</button>';
}

async function render() {
  const { user } = await api('/api/auth/me');
  if (!user) {
    renderLogin();
    return;
  }

  sessionInfo.innerHTML = `<span class="badge">${roleLabel(user.role)}: ${user.full_name}</span> ${logoutButton()}`;
  document.getElementById('logoutBtn').onclick = async () => {
    await api('/api/auth/logout', { method: 'POST' });
    location.reload();
  };

  const [dashboard, clubsData, enrollmentsData] = await Promise.all([
    api('/api/dashboard'),
    api('/api/clubs'),
    api('/api/enrollments'),
  ]);

  const topStats = `
    <section class="section card">
      <h2>แดชบอร์ด</h2>
      <div class="grid">
        <div class="stat"><div>จำนวนนักเรียน</div><div class="num">${dashboard.totalStudents}</div></div>
        <div class="stat"><div>จำนวนชุมนุม</div><div class="num">${dashboard.totalClubs}</div></div>
        <div class="stat"><div>บัญชีของคุณ</div><div class="num">${roleLabel(user.role)}</div></div>
      </div>
    </section>
  `;

  const clubsSection = buildClubsSection(user, clubsData.clubs);
  const enrollmentSection = buildEnrollmentSection(user, clubsData.clubs, enrollmentsData);
  const adminSection = user.role === 'super_admin' ? await buildAdminSection() : '';

  app.innerHTML = `${topStats}${clubsSection}${enrollmentSection}${adminSection}`;
  bindHandlers(user);
}

function buildClubsSection(user, clubs) {
  const rows = clubs
    .map(
      (club) => `
      <tr>
        <td><strong>${club.name}</strong><br><small>${club.description || '-'}</small></td>
        <td>${club.teacher_name}</td>
        <td>${club.enrolled} / ${club.capacity}</td>
        <td>
          ${(user.role === 'super_admin' || user.role === 'club_admin')
            ? `<div class="actions"><button class="ghost edit-club" data-id="${club.id}">แก้ไข</button>${
                user.role === 'super_admin'
                  ? `<button class="danger delete-club" data-id="${club.id}">ลบ</button>`
                  : ''
              }</div>`
            : '-'}
        </td>
      </tr>
    `
    )
    .join('');

  const form =
    user.role === 'super_admin'
      ? `
      <form id="createClubForm" class="stack card">
        <h3>เพิ่มชุมนุมใหม่</h3>
        <label>ชื่อชุมนุม <input name="name" required /></label>
        <label>ครูที่ปรึกษา <input name="teacher_name" required /></label>
        <label>จำนวนรับ <input name="capacity" type="number" min="1" required /></label>
        <label>คำอธิบาย <textarea name="description" rows="2"></textarea></label>
        <button type="submit">บันทึกชุมนุม</button>
        <p id="clubMessage" class="notice"></p>
      </form>
      `
      : '';

  return `
    <section class="section card">
      <div class="toolbar"><h2>ข้อมูลชุมนุม</h2></div>
      <table class="table">
        <thead><tr><th>ชุมนุม</th><th>ครูผู้รับผิดชอบ</th><th>จำนวนสมาชิก</th><th>จัดการ</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="4">ยังไม่มีข้อมูล</td></tr>'}</tbody>
      </table>
    </section>
    ${form}
  `;
}

function buildEnrollmentSection(user, clubs, enrollmentData) {
  if (user.role === 'student') {
    const enrolled = enrollmentData.enrollment;
    const options = clubs.map((club) => `<option value="${club.id}">${club.name} (${club.enrolled}/${club.capacity})</option>`).join('');
    return `
      <section class="section card">
        <h2>ลงทะเบียนชุมนุม</h2>
        ${
          enrolled
            ? `<p class="success">คุณลงทะเบียนแล้ว: <strong>${enrolled.club_name}</strong> (ครู: ${enrolled.teacher_name})</p>`
            : `<form id="enrollForm" class="stack">
                <label>เลือกชุมนุม
                  <select name="club_id" required>
                    <option value="">-- เลือกชุมนุม --</option>
                    ${options}
                  </select>
                </label>
                <button type="submit">ยืนยันการลงทะเบียน</button>
                <p id="enrollMessage" class="notice"></p>
              </form>`
        }
      </section>
    `;
  }

  const rows = (enrollmentData.enrollments || [])
    .map(
      (item) => `
      <tr>
        <td>${item.student_name}</td>
        <td>${item.grade_level || '-'}</td>
        <td>${item.club_name}</td>
        <td>${new Date(item.enrolled_at).toLocaleString('th-TH')}</td>
        <td><button class="danger remove-enrollment" data-id="${item.id}">ยกเลิก</button></td>
      </tr>
    `
    )
    .join('');

  return `
    <section class="section card">
      <h2>รายการลงทะเบียน</h2>
      <table class="table">
        <thead><tr><th>นักเรียน</th><th>ระดับชั้น</th><th>ชุมนุม</th><th>เวลา</th><th>จัดการ</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="5">ยังไม่มีการลงทะเบียน</td></tr>'}</tbody>
      </table>
    </section>
  `;
}

async function buildAdminSection() {
  const usersData = await api('/api/users');
  const clubOptions = (await api('/api/clubs')).clubs
    .map((club) => `<option value="${club.id}">${club.name}</option>`)
    .join('');

  const rows = usersData.users
    .map(
      (user) => `
      <tr>
        <td>${user.full_name}</td>
        <td>${user.username}</td>
        <td>${roleLabel(user.role)}</td>
        <td>${user.club_name || '-'}</td>
      </tr>
    `
    )
    .join('');

  return `
    <section class="section card">
      <h2>ระบบแอดมิน</h2>
      <p class="notice">จัดการผู้ใช้และกำหนดแอดมินย่อยสำหรับชุมนุมของครูแต่ละคน</p>
      <form id="createClubAdminForm" class="stack">
        <label>ชื่อผู้ใช้ <input name="username" required /></label>
        <label>รหัสผ่าน <input name="password" type="password" required /></label>
        <label>ชื่อ-นามสกุล <input name="full_name" required /></label>
        <label>ชุมนุมที่ดูแล <select name="club_id" required><option value="">-- เลือก --</option>${clubOptions}</select></label>
        <button type="submit">เพิ่มแอดมินย่อย</button>
        <p id="adminMessage" class="notice"></p>
      </form>
      <h3>รายการผู้ใช้ทั้งหมด</h3>
      <table class="table">
        <thead><tr><th>ชื่อ</th><th>ชื่อผู้ใช้</th><th>บทบาท</th><th>ชุมนุมที่ดูแล</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </section>
  `;
}

function bindHandlers(user) {
  const createClubForm = document.getElementById('createClubForm');
  if (createClubForm) {
    createClubForm.onsubmit = async (event) => {
      event.preventDefault();
      const formData = Object.fromEntries(new FormData(createClubForm).entries());
      try {
        await api('/api/clubs', { method: 'POST', body: JSON.stringify(formData) });
        setMessage(document.getElementById('clubMessage'), 'เพิ่มชุมนุมเรียบร้อย', 'success');
        setTimeout(() => location.reload(), 500);
      } catch (error) {
        setMessage(document.getElementById('clubMessage'), error.message, 'error');
      }
    };
  }

  const enrollForm = document.getElementById('enrollForm');
  if (enrollForm) {
    enrollForm.onsubmit = async (event) => {
      event.preventDefault();
      const payload = Object.fromEntries(new FormData(enrollForm).entries());
      try {
        await api('/api/enrollments', { method: 'POST', body: JSON.stringify(payload) });
        setMessage(document.getElementById('enrollMessage'), 'ลงทะเบียนสำเร็จ', 'success');
        setTimeout(() => location.reload(), 600);
      } catch (error) {
        setMessage(document.getElementById('enrollMessage'), error.message, 'error');
      }
    };
  }

  const createClubAdminForm = document.getElementById('createClubAdminForm');
  if (createClubAdminForm) {
    createClubAdminForm.onsubmit = async (event) => {
      event.preventDefault();
      const payload = Object.fromEntries(new FormData(createClubAdminForm).entries());
      try {
        await api('/api/users/club-admin', { method: 'POST', body: JSON.stringify(payload) });
        setMessage(document.getElementById('adminMessage'), 'เพิ่มแอดมินย่อยเรียบร้อย', 'success');
        setTimeout(() => location.reload(), 600);
      } catch (error) {
        setMessage(document.getElementById('adminMessage'), error.message, 'error');
      }
    };
  }

  document.querySelectorAll('.delete-club').forEach((button) => {
    button.onclick = async () => {
      if (!confirm('ยืนยันการลบชุมนุม?')) return;
      await api(`/api/clubs/${button.dataset.id}`, { method: 'DELETE' });
      location.reload();
    };
  });

  document.querySelectorAll('.edit-club').forEach((button) => {
    button.onclick = async () => {
      const name = prompt('ชื่อชุมนุมใหม่');
      const teacher_name = prompt('ชื่อครูผู้รับผิดชอบใหม่');
      const capacity = prompt('จำนวนรับใหม่');
      const description = prompt('คำอธิบาย');
      if (!name || !teacher_name || !capacity) return;
      await api(`/api/clubs/${button.dataset.id}`, {
        method: 'PUT',
        body: JSON.stringify({ name, teacher_name, capacity, description }),
      });
      location.reload();
    };
  });

  if (user.role !== 'student') {
    document.querySelectorAll('.remove-enrollment').forEach((button) => {
      button.onclick = async () => {
        if (!confirm('ต้องการยกเลิกรายการนี้หรือไม่?')) return;
        await api(`/api/enrollments/${button.dataset.id}`, { method: 'DELETE' });
        location.reload();
      };
    });
  }
}

function renderLogin() {
  sessionInfo.innerHTML = '';
  app.innerHTML = '';
  app.append(loginTemplate.content.cloneNode(true));
  const form = document.getElementById('loginForm');

  form.onsubmit = async (event) => {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(form).entries());
    try {
      await api('/api/auth/login', { method: 'POST', body: JSON.stringify(payload) });
      render();
    } catch (error) {
      alert(error.message);
    }
  };
}

render().catch((error) => {
  app.innerHTML = `<section class="card"><h2>เกิดข้อผิดพลาด</h2><p class="error">${error.message}</p></section>`;
});
