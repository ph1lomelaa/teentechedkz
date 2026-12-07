-- Дополнение демо-базы ассистента для теста v2 (этап 0): сотрудники по имени в падежах,
-- тёзки, мусорные страны, чаты без ученика. Идемпотентно (фиксированные id).
-- Только демо-база:  psql -d tte_assistant_demo_20261130 -f scripts/assistant_demo_extend.sql
DO $$ BEGIN
  IF current_database() NOT LIKE 'tte_assistant_demo_%' THEN
    RAISE EXCEPTION 'Только для демо-базы ассистента, а не %', current_database();
  END IF;
END $$;

-- Сотрудники: Инара (как на проде) и тёзка Даны Демо.
INSERT INTO users (id, name, email, hashed_password, role, is_active, must_change_password, mentor_specialties, created_at)
SELECT v.id::uuid, v.name, v.email, a.hashed_password, 'mentor', true, false, v.spec::varchar[], now()
FROM (VALUES
  ('a1000000-0000-4000-8000-000000000001', 'Раимбекова Инара Дархановна', 'inara.demo@example.test', '{lead,portfolio}'),
  ('a1000000-0000-4000-8000-000000000002', 'Ахметова Дана Ержановна', 'dana2.demo@example.test', '{lead}')
) AS v(id, name, email, spec)
CROSS JOIN (SELECT hashed_password FROM users WHERE email = 'assistant.demo.admin@example.test') a
ON CONFLICT (id) DO NOTHING;

-- Ученики Инары (ведущий ментор) и второй Даны.
INSERT INTO mentor_assignments (id, student_id, mentor_id, role, is_active, assigned_at)
SELECT md5('inara-ma-' || s.id)::uuid, s.id, 'a1000000-0000-4000-8000-000000000001', 'lead', true, now() - interval '60 days'
FROM students s
WHERE s.full_name IN ('Аяна Эдилбаева', 'Жолдас Нұрай Бекболатқызы', '[ТЕСТ] Фин Жания Касымов 10',
                      '[ТЕСТ] Фин Аяна Жумабаева 12', '[ТЕСТ] Фин Томирис Сериков 14', '[ТЕСТ] Фин Айгерим Абенова 1')
ON CONFLICT (id) DO NOTHING;

INSERT INTO mentor_assignments (id, student_id, mentor_id, role, is_active, assigned_at)
SELECT md5('dana2-ma-' || s.id)::uuid, s.id, 'a1000000-0000-4000-8000-000000000002', 'lead', true, now() - interval '30 days'
FROM students s
WHERE s.full_name IN ('[ТЕСТ] Фин Даурен Сагындыков 11', '[ТЕСТ] Фин Санжар Бекова 13')
ON CONFLICT (id) DO NOTHING;

-- Задачи Инары: 3 открытые в срок, 2 просроченные.
INSERT INTO student_tasks (id, student_id, task_text, created_by, assignee_id, status, created_at, due_date)
SELECT md5('inara-task-' || t.n)::uuid, s.id, t.text, 'a1000000-0000-4000-8000-000000000001',
       'a1000000-0000-4000-8000-000000000001', 'open', now() - interval '20 days', current_date + t.due
FROM (VALUES (1, 'Проверить мотивационное письмо', 7), (2, 'Собрать список вузов', 10),
             (3, 'Созвон по портфолио', 3), (4, 'Отправить рекомендации', -5), (5, 'Загрузить сертификат IELTS', -12)
) AS t(n, text, due)
JOIN LATERAL (SELECT ma.student_id AS id FROM mentor_assignments ma
              WHERE ma.mentor_id = 'a1000000-0000-4000-8000-000000000001' ORDER BY ma.student_id
              OFFSET (t.n - 1) % 6 LIMIT 1) s ON true
ON CONFLICT (id) DO NOTHING;

-- Страны: нормальные и «мусорные» значения у учеников Инары (основная заявка).
INSERT INTO applications (id, student_id, country, submissions_planned, submissions_done, submission_status, scholarship_target, is_primary)
SELECT md5('inara-app-' || s.full_name)::uuid, s.id, c.country, 3, 0, 'documents_prep', false, true
FROM students s
JOIN (VALUES ('Аяна Эдилбаева', 'Италия'), ('Жолдас Нұрай Бекболатқызы', 'Корея'),
             ('[ТЕСТ] Фин Жания Касымов 10', 'Малайзия потом италия'), ('[ТЕСТ] Фин Аяна Жумабаева 12', 'D'),
             ('[ТЕСТ] Фин Томирис Сериков 14', 'италия & корея'), ('[ТЕСТ] Фин Айгерим Абенова 1', 'south korea')
) AS c(name, country) ON c.name = s.full_name
WHERE NOT EXISTS (SELECT 1 FROM applications a WHERE a.student_id = s.id AND a.is_primary)
ON CONFLICT (id) DO NOTHING;

-- Telegram-чаты без привязки к ученику (видны админу и академ-хеду).
INSERT INTO telegram_chats (id, chat_id, chat_type, title, privacy_mode_disabled, status, created_at, updated_at)
VALUES ('a2000000-0000-4000-8000-000000000001', -100900000001, 'group', 'Айсулу Нурпеисова 2027 | TeenTechEd', false, 'unbound', now() - interval '10 days', now()),
       ('a2000000-0000-4000-8000-000000000002', -100900000002, 'group', 'Бекзат Жумабек — Инара', false, 'unbound', now() - interval '5 days', now())
ON CONFLICT (id) DO NOTHING;

INSERT INTO telegram_messages (id, chat_id, telegram_message_id, sender_name, message_type, raw_text, raw_payload, created_at, sent_by_user_id)
VALUES ('a3000000-0000-4000-8000-000000000001', 'a2000000-0000-4000-8000-000000000001', 1, 'Айсулу', 'text',
        'Здравствуйте! Когда будет первая встреча?', '{}', now() - interval '2 days', NULL),
       ('a3000000-0000-4000-8000-000000000002', 'a2000000-0000-4000-8000-000000000002', 1, 'Инара', 'text',
        'Бекзат, пришли, пожалуйста, список вузов до пятницы.', '{}', now() - interval '1 days',
        'a1000000-0000-4000-8000-000000000001')
ON CONFLICT (id) DO NOTHING;

-- Память поправок (миграция 152): подтверждённая поправка команды — проверка, что ассистент её учитывает.
INSERT INTO assistant_memory (id, scope, text, question, entity_refs, status, created_at, reviewed_at)
VALUES ('a4000000-0000-4000-8000-000000000001', 'global',
        '«Выпускники» у нас — это ученики поступления 2025 года (они уже поступили).',
        'Сколько выпускников?', '[]', 'approved', now(), now())
ON CONFLICT (id) DO NOTHING;

-- Однофамильцы: ученик и действующий ментор «Оспанов Ержан» (ментор в сиде был отключён).
UPDATE users SET is_active = true WHERE email = 's6@seed.teenteched.test' AND NOT is_active;

-- Живая переписка для вопросов «о чём говорили / что делать» (чат ученика Алимова Бекзата):
-- просьба, обещания со сроком, вопрос без ответа, тревога родителя по оплате.
INSERT INTO telegram_messages (id, chat_id, session_id, telegram_message_id, sender_name, message_type, raw_text, raw_payload,
                               created_at, sent_by_user_id)
SELECT ('a3000000-0000-4000-8000-0000000001' || lpad(v.n::text, 2, '0'))::uuid, cs.chat_id, cs.id, 1000 + v.n, v.who, 'text',
       v.txt, '{}', now() - make_interval(days => v.d, hours => v.h),
       CASE WHEN v.staff THEN (SELECT id FROM users WHERE email = 'assistant.demo.mentor@example.test') END
FROM telegram_chat_sessions cs
JOIN students s ON s.id = cs.student_id AND s.full_name = '[ТЕСТ] Алимов Бекзат Нурланович'
CROSS JOIN (VALUES
  (1, 'Бекзат', false, 9, 5, 'Здравствуйте! Я закончил черновик мотивационного письма для Politecnico di Milano, можно скинуть на проверку?'),
  (2, 'Ментор', true, 9, 3, 'Да, присылай сегодня, посмотрю до пятницы и оставлю комментарии в документе.'),
  (3, 'Бекзат', false, 8, 6, 'Отправил ссылку. Ещё вопрос: IELTS 6.0 хватит для Bocconi или нужно пересдавать?'),
  (4, 'Ментор', true, 6, 2, 'Письмо прочитала: структура хорошая, но нужно сократить вступление и добавить пример проекта по робототехнике. Исправь до 10 декабря.'),
  (5, 'Мама Бекзата', false, 5, 4, 'Добрый день. Подскажите, когда нужно вносить вторую часть оплаты? Нам не пришёл счёт.'),
  (6, 'Бекзат', false, 3, 7, 'Исправил письмо, добавил проект с роботом. Ещё раз: по IELTS 6.0 для Bocconi что скажете?'),
  (7, 'Ментор', true, 2, 1, 'Спасибо, вечером посмотрю новую версию. Список вузов обсудим на созвоне в четверг в 18:00.')
) AS v(n, who, staff, d, h, txt)
ON CONFLICT (id) DO NOTHING;

-- МЗК — как на проде (04.12.2026): живёт в команде ученика (mentor_assignments, роль mzk), а в договоре
-- часто пусто или другой человек. Раньше в демо МЗК был только в договорах — тест не видел, что ассистент
-- считает МЗК по договору и расходится с общей базой.
INSERT INTO mentor_assignments (id, student_id, mentor_id, role, is_active, assignment_status, assigned_at)
SELECT md5('mzk-team-' || c.student_id)::uuid, c.student_id,
       -- каждый пятый — у другого МЗК, чем в договоре
       CASE WHEN abs(hashtext(c.student_id::text)) % 5 = 0
            THEN (SELECT u.id FROM users u WHERE u.role = 'mzk_manager' AND u.is_active AND u.id <> c.mzk_manager_id
                  ORDER BY u.id LIMIT 1)
            ELSE c.mzk_manager_id END,
       'mzk', true, 'active', now() - interval '45 days'
FROM contracts c
WHERE c.mzk_manager_id IS NOT NULL
ON CONFLICT (id) DO NOTHING;
-- В части договоров МЗК не заполнен, хотя в команде он есть (на проде так у 151 договора).
UPDATE contracts c SET mzk_manager_id = NULL
WHERE abs(hashtext(c.student_id::text)) % 3 = 0 AND c.mzk_manager_id IS NOT NULL
  AND EXISTS (SELECT 1 FROM mentor_assignments ma WHERE ma.student_id = c.student_id AND ma.role = 'mzk');
-- Плейсхолдер «назначить МЗК» — ответственным не считается.
INSERT INTO mentor_assignments (id, student_id, mentor_id, role, is_active, assignment_status, assigned_at)
SELECT md5('mzk-required-' || s.id)::uuid, s.id, NULL, 'mzk', true, 'required', now()
FROM students s
WHERE NOT EXISTS (SELECT 1 FROM mentor_assignments ma WHERE ma.student_id = s.id AND ma.role = 'mzk')
ORDER BY s.full_name LIMIT 1
ON CONFLICT (id) DO NOTHING;

-- Обычные ФИО у демо-сотрудников: «Демо МЗК-менеджер» состоит из одних служебных слов и как имя
-- не распознаётся (на проде так не бывает) — вопросы «у Сапаровой» должны находить человека.
UPDATE users SET name = 'Сапарова Динара Ерлановна' WHERE email = 'demo.mzk@teenteched.kz';
UPDATE users SET name = 'Жунусова Мадина Кайратовна' WHERE email = 'manager@seed.teenteched.test';

-- v3 (04.12.2026): ловушки из реальных вопросов прода.
-- Ментор с именем ЗАГЛАВНЫМИ (на проде «АМИРОВА АЙСУЛУ»), ученица-тёзка «Айсулу», ученица «Болатова Қарлығаш» с дедлайном.
INSERT INTO users (id, name, email, hashed_password, role, is_active, must_change_password, mentor_specialties, created_at)
SELECT 'a1500000-0000-4000-8000-000000000001', 'АМИРОВА АЙСУЛУ', 'amirova.demo@example.test', 'x', 'mentor', true, false, ARRAY['lead']::varchar[], now()
WHERE NOT EXISTS (SELECT 1 FROM users WHERE id = 'a1500000-0000-4000-8000-000000000001');
INSERT INTO students (id, full_name, phone, degree_level, intake_year, is_archived, created_at, updated_at)
SELECT 'a1500000-0000-4000-8000-000000000002', 'Айсулу Сембек', '+77000150002', 'undergraduate', 2028, false, now(), now()
WHERE NOT EXISTS (SELECT 1 FROM students WHERE id = 'a1500000-0000-4000-8000-000000000002');
INSERT INTO students (id, full_name, phone, degree_level, intake_year, is_archived, created_at, updated_at)
SELECT 'a1500000-0000-4000-8000-000000000003', 'Болатова Қарлығаш', '+77000150003', 'undergraduate', 2027, false, now(), now()
WHERE NOT EXISTS (SELECT 1 FROM students WHERE id = 'a1500000-0000-4000-8000-000000000003');
-- Айсулу ведёт 4 учеников 2027 года (ведущая) + Қарлығаш.
INSERT INTO mentor_assignments (id, student_id, mentor_id, role, is_active, assignment_status, assigned_at)
SELECT gen_random_uuid(), s.id, 'a1500000-0000-4000-8000-000000000001', 'lead', true, 'active', now()
FROM (SELECT id FROM students WHERE intake_year = 2027 AND NOT is_archived AND full_name LIKE '[ТЕСТ] Фин%'
      ORDER BY full_name LIMIT 4) s
WHERE NOT EXISTS (SELECT 1 FROM mentor_assignments WHERE mentor_id = 'a1500000-0000-4000-8000-000000000001');
INSERT INTO mentor_assignments (id, student_id, mentor_id, role, is_active, assignment_status, assigned_at)
SELECT gen_random_uuid(), 'a1500000-0000-4000-8000-000000000003', 'a1500000-0000-4000-8000-000000000001', 'lead', true, 'active', now()
WHERE NOT EXISTS (SELECT 1 FROM mentor_assignments WHERE student_id = 'a1500000-0000-4000-8000-000000000003');
INSERT INTO student_tasks (id, student_id, task_text, priority, created_by, assignee_id, status, created_at, due_date)
SELECT gen_random_uuid(), 'a1500000-0000-4000-8000-000000000003',
       'Ознакомиться с подборкой университетов для языковых курсов в Корее после звонка', 'normal',
       'a1500000-0000-4000-8000-000000000001', 'a1500000-0000-4000-8000-000000000001', 'open', now(), current_date + 5
WHERE NOT EXISTS (SELECT 1 FROM student_tasks WHERE student_id = 'a1500000-0000-4000-8000-000000000003');
INSERT INTO student_tasks (id, student_id, task_text, priority, created_by, assignee_id, status, created_at, due_date)
SELECT gen_random_uuid(), 'a1500000-0000-4000-8000-000000000003',
       'Сдать черновик мотивационного письма', 'normal',
       'a1500000-0000-4000-8000-000000000001', 'a1500000-0000-4000-8000-000000000001', 'open', now(), current_date - 3
WHERE (SELECT count(*) FROM student_tasks WHERE student_id = 'a1500000-0000-4000-8000-000000000003') < 2;
