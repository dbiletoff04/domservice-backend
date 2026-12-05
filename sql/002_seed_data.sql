-- Начальное заполнение справочников (Р1 + Р2)

INSERT INTO user_role (role_code, name, description) VALUES
    ('resident',   'Житель',          'Подаёт заявки, смотрит статусы, получает уведомления, подтверждает или возвращает работу'),
    ('dispatcher', 'Диспетчер',       'Регистрирует заявки по звонку, назначает мастера и срок, отклоняет и обрабатывает возвраты'),
    ('master',     'Мастер',          'Видит назначенные заявки, отмечает выполнение'),
    ('manager',    'Руководитель УК', 'Формирует отчёт для ГИС ЖКХ')
ON CONFLICT (role_code) DO NOTHING;

INSERT INTO request_status (status_code, name, description) VALUES
    ('accepted',             'Принята',               'Заявка создана жителем или диспетчером'),
    ('master_assigned',      'Мастер назначен',       'Назначены мастер и ориентировочный срок; после возврата выполняется заново'),
    ('pending_confirmation', 'Ожидает подтверждения', 'Мастер отметил работу выполненной, ожидается ответ жителя'),
    ('closed',               'Закрыта',               'Житель подтвердил выполнение работ'),
    ('returned',             'Возвращена',            'Житель сообщил, что проблема не решена; комментарий сохранён в истории'),
    ('rejected',             'Отклонена',             'Диспетчер отклонил ошибочно направленную заявку с обязательной причиной')
ON CONFLICT (status_code) DO NOTHING;

INSERT INTO management_company (name, contact_phone) VALUES
    ('УК «Домсервис» (пилот)', '+78443000000'),
    ('УК «Волга-Сервис»',      '+78443000002')
ON CONFLICT (name) DO NOTHING;

-- Дома двух разных УК и один дом без привязки к УК (для проверки стенда по Р2)
INSERT INTO house (address, company_id)
SELECT 'г. Волжский, ул. Ленина, д. 97', company_id FROM management_company WHERE name = 'УК «Домсервис» (пилот)'
ON CONFLICT (address) DO NOTHING;

INSERT INTO house (address, company_id)
SELECT 'г. Волжский, ул. Мира, д. 15', company_id FROM management_company WHERE name = 'УК «Домсервис» (пилот)'
ON CONFLICT (address) DO NOTHING;

INSERT INTO house (address, company_id)
SELECT 'г. Волжский, пр. Дружбы, д. 44', company_id FROM management_company WHERE name = 'УК «Волга-Сервис»'
ON CONFLICT (address) DO NOTHING;

INSERT INTO house (address, company_id) VALUES
    ('г. Волжский, ул. Спортивная, д. 3', NULL)
ON CONFLICT (address) DO NOTHING;

INSERT INTO problem_category (name, is_active) VALUES
    ('Сантехника',    TRUE),
    ('Электрика',     TRUE),
    ('Отопление',     TRUE),
    ('Водоснабжение', TRUE),
    ('Лифт',          TRUE),
    ('Другое',        TRUE)
ON CONFLICT (name) DO NOTHING;