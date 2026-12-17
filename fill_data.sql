-- =====================================================================
--  Загрузка тестовых данных (1000 объектов РНТД, seed = 42).
--  Выполнять в SQL Editor в Supabase: вставить целиком, нажать Run.
--
--  Данные генерируются средствами самого SQL: арифметика по номеру строки
--  делает набор детерминированным, при повторном запуске получаются те же
--  значения. Пулер Supavisor в этом пути не участвует, поэтому COPY,
--  pipeline и лимиты времени, мешавшие загрузке из Python, здесь ни при чём.
--
--  Порядок вставки соответствует зависимостям по внешним ключам.
-- =====================================================================

-- Снимаем лимит времени на запрос, если он задан на уровне роли
select set_config('statement_timeout', '0', false);

-- Очистка: порядок обратный зависимостям
truncate status_history, payment, contract, document,
         object_rights_holder, object_author, report,
         rntd_object, rights_holder, author, app_user
restart identity cascade;

-- ------------------------------------------------------------ пользователи (500)
insert into app_user (id, email, full_name, role, department, created_at)
select g,
       'user' || g || '@org.ru',
       (array['Иванов','Смирнов','Кузнецов','Попов','Васильев','Петров','Соколов',
              'Михайлов','Новиков','Фёдоров','Морозов','Волков','Алексеев','Лебедев',
              'Семёнов','Егоров','Павлов','Козлов','Степанов','Николаев','Орлов',
              'Андреев','Макаров','Никитин','Захаров','Зайцев','Соловьёв','Борисов',
              'Яковлев','Григорьев','Романов','Воробьёв','Сергеев','Кузьмин','Фролов',
              'Александров','Дмитриев','Королёв','Гусев','Киселёв','Ильин','Максимов',
              'Поляков','Сорокин','Виноградов','Ковалёв','Белов','Медведев','Антонов',
              'Тарасов'])[1 + (g % 50)]
         || ' '
         || (array['Александр','Дмитрий','Максим','Сергей','Андрей','Алексей','Артём',
                  'Илья','Кирилл','Михаил','Никита','Матвей','Роман'])[1 + (g % 13)]
         || ' '
         || (array['Иванович','Петрович','Сергеевич','Андреевич','Михайлович',
                  'Алексеевич','Дмитриевич','Николаевич','Владимирович','Юрьевич',
                  'Борисович','Олегович'])[1 + (g % 12)],
       case when g % 20 < 14 then 'researcher'
            when g % 20 < 17 then 'manager'
            when g % 20 < 19 then 'accountant'
            else 'admin' end,
       (array['Отдел информатики','Отдел химии','Отдел физики','Отдел биологии',
              'Патентный отдел','Бухгалтерия'])[1 + (g % 6)],
       timestamp '2024-01-01' + ((g * 13) % 700) * interval '1 day'
from generate_series(1, 500) as t(g);

-- ------------------------------------------------------------ авторы (480)
insert into author (id, full_name, snils_mask, email, organization)
select g,
       (array['Иванов','Смирнов','Кузнецов','Попов','Васильев','Петров','Соколов',
              'Михайлов','Новиков','Фёдоров','Морозов','Волков','Алексеев','Лебедев',
              'Семёнов','Егоров','Павлов','Козлов','Степанов','Николаев','Орлов',
              'Андреев','Макаров','Никитин','Захаров','Зайцев','Соловьёв','Борисов',
              'Яковлев','Григорьев','Романов','Воробьёв','Сергеев','Кузьмин','Фролов',
              'Александров','Дмитриев','Королёв','Гусев','Киселёв','Ильин','Максимов',
              'Поляков','Сорокин','Виноградов','Ковалёв','Белов','Медведев','Антонов',
              'Тарасов'])[1 + ((g * 3) % 50)]
         || ' '
         || (array['Александр','Дмитрий','Максим','Сергей','Андрей','Алексей','Артём',
                  'Илья','Кирилл','Михаил','Никита','Матвей','Роман'])[1 + ((g * 7) % 13)]
         || ' '
         || (array['Иванович','Петрович','Сергеевич','Андреевич','Михайлович',
                  'Алексеевич','Дмитриевич','Николаевич','Владимирович','Юрьевич',
                  'Борисович','Олегович'])[1 + ((g * 5) % 12)],
       lpad((100 + g % 99)::text, 3, '0') || '-'
         || lpad((100 + (g * 7) % 899)::text, 3, '0') || '-'
         || lpad((100 + (g * 11) % 899)::text, 3, '0') || ' '
         || lpad((10 + g % 89)::text, 2, '0'),
       'a' || g || '@org.ru',
       'ФГБОУ ВО «Технический университет»'
from generate_series(1, 480) as t(g);

-- ------------------------------------------------------------ правообладатели (240)
insert into rights_holder (id, name, kind, inn_mask)
select g,
       case when g % 4 = 0
            then (array['Иванов','Смирнов','Кузнецов','Попов','Васильев','Петров',
                        'Соколов','Михайлов','Новиков','Фёдоров'])[1 + (g % 10)]
                 || ' ' || (array['Иван','Пётр','Сергей','Андрей','Михаил',
                                 'Алексей'])[1 + (g % 6)] || 'ович'
            else 'ФГБОУ ВО «Технический университет»' end,
       case when g % 4 = 0 then 'person' else 'organization' end,
       lpad(((g * 7919) % 10000000000)::text, 10, '0')
from generate_series(1, 240) as t(g);

-- ------------------------------------------------------------ объекты РНТД (1000)
with base as (
    select g,
           (array['invention','utility_model','software','database','know_how'])[1 + (g % 5)] as otype,
           case when g % 20 < 12 then 'registered'
                when g % 20 < 15 then 'review'
                when g % 20 < 17 then 'draft'
                when g % 20 < 19 then 'archived'
                else 'rejected' end as st,
           date '2019-06-01' + ((g * 17) % 2400) as submitted
    from generate_series(1, 1000) as t(g)
),
calc as (
    select *,
           case when st in ('draft', 'review') then null
                else submitted + 30 end as registered
    from base
)
insert into rntd_object (id, reg_number, object_type, title, status,
                         protection_state, submitted_at, registered_at,
                         protection_until, department, created_at, updated_at)
select g,
       'RNTD-' || lpad(g::text, 6, '0'),
       otype,
       (array['Способ','Устройство','Программа для ЭВМ','База данных',
              'Секрет производства'])[1 + (g % 5)] || ' №' || g,
       st,
       case when st = 'registered'
            then (case when g % 4 = 0 then 'expired'
                       when g % 7 = 0 then 'pending'
                       else 'valid' end)
            else 'none' end,
       submitted,
       registered,
       case when st = 'registered' and g % 4 <> 0 and g % 7 <> 0
            then (registered + interval '20 years')::date end,
       (array['Отдел информатики','Отдел химии','Отдел физики','Отдел биологии',
              'Патентный отдел','Бухгалтерия'])[1 + (g % 6)],
       submitted::timestamp + interval '9 hours',
       submitted::timestamp + interval '9 hours'
from calc;

-- ------------------------------------------------------------ связи объект-автор (720)
insert into object_author (object_id, author_id, author_order)
select g,
       1 + ((g * 7) % 480),
       case when g % 3 = 0 then 2 else 1 end
from generate_series(1, 720) as t(g)
on conflict do nothing;

-- ------------------------------------------------------------ связи объект-правообладатель (310)
insert into object_rights_holder (object_id, rights_holder_id, share_percent)
select 1 + ((g * 3) % 1000),
       1 + (g % 240),
       case when g % 5 = 0 then 50.00 else 100.00 end
from generate_series(1, 310) as t(g)
on conflict do nothing;

-- ------------------------------------------------------------ документы (1240)
insert into document (id, object_id, kind, file_name, size_bytes, uploaded_at)
select g,
       1 + ((g * 7) % 1000),
       (array['certificate','application','act','contract_copy','other'])[1 + (g % 5)],
       'doc_' || g || '.pdf',
       50000 + ((g * 977) % 4000000),
       timestamp '2024-01-01' + ((g * 11) % 700) * interval '1 day'
from generate_series(1, 1240) as t(g);

-- ------------------------------------------------------------ договоры (310)
insert into contract (id, reg_number, object_id, kind, amount, signed_at, status)
select g,
       'DOG-' || lpad(g::text, 5, '0'),
       1 + ((g * 13) % 1000),
       (array['license','assignment','research','other'])[1 + (g % 4)],
       ((100000 + (g * 7919) % 9000000))::numeric(14,2),
       date '2022-01-01' + ((g * 23) % 900),
       (array['signed','closed','draft','terminated'])[1 + (g % 4)]
from generate_series(1, 310) as t(g);

-- ------------------------------------------------------------ платежи (860)
insert into payment (id, contract_id, object_id, kind, amount, paid_at, purpose)
select g,
       1 + (g % 310),
       1 + ((g * 13) % 1000),
       (array['income','expense','fee'])[1 + (g % 3)],
       ((5000 + (g * 3571) % 1500000))::numeric(14,2),
       date '2022-01-01' + ((g * 29) % 900),
       (array['Оплата по договору','Пошлина за регистрацию',
              'Вознаграждение авторам','Экспертиза заявки'])[1 + (g % 4)]
from generate_series(1, 860) as t(g);

-- ------------------------------------------------------------ история статусов (2130)
insert into status_history (id, object_id, status_from, status_to, changed_at, changed_by)
select g,
       1 + (g % 1000),
       case when g % 3 = 0 then null
            when g % 3 = 1 then 'draft'
            else 'review' end,
       case when g % 3 = 0 then 'review'
            else 'registered' end,
       timestamp '2024-01-01' + ((g * 5) % 760) * interval '1 day'
                             + ((g * 37) % 1440) * interval '1 minute',
       1 + (g % 500)
from generate_series(1, 2130) as t(g);

-- ------------------------------------------------------------ выравниваем последовательности
select setval(pg_get_serial_sequence('app_user', 'id'),
              (select max(id) from app_user));
select setval(pg_get_serial_sequence('author', 'id'),
              (select max(id) from author));
select setval(pg_get_serial_sequence('rights_holder', 'id'),
              (select max(id) from rights_holder));
select setval(pg_get_serial_sequence('rntd_object', 'id'),
              (select max(id) from rntd_object));
select setval(pg_get_serial_sequence('document', 'id'),
              (select max(id) from document));
select setval(pg_get_serial_sequence('contract', 'id'),
              (select max(id) from contract));
select setval(pg_get_serial_sequence('payment', 'id'),
              (select max(id) from payment));
select setval(pg_get_serial_sequence('status_history', 'id'),
              (select max(id) from status_history));

-- ------------------------------------------------------------ проверка
select 'app_user' as table_name, count(*) as rows from app_user
union all select 'author', count(*) from author
union all select 'rights_holder', count(*) from rights_holder
union all select 'rntd_object', count(*) from rntd_object
union all select 'object_author', count(*) from object_author
union all select 'object_rights_holder', count(*) from object_rights_holder
union all select 'document', count(*) from document
union all select 'contract', count(*) from contract
union all select 'payment', count(*) from payment
union all select 'status_history', count(*) from status_history
order by table_name;
