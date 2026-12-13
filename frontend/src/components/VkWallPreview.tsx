import { Material } from "../api";
import { PostPreview } from "./PostPreview";

const COMMUNITY = "Агентство мировых судей Красноярского края";

export function VkWallPreview({ material, title, text }: { material: Material; title: string; text: string }) {
  return (
    <div className="vk-wall">
      <div className="vk-wall-header" aria-hidden="true">
        <span className="vk-mark">ВК</span>
        <strong>ВКонтакте</strong>
        <span className="vk-search">Поиск</span>
      </div>
      <div className="vk-wall-layout">
        <div className="vk-wall-menu" aria-hidden="true">Блог · Разработчикам<br />Для бизнеса · Авторам</div>
        <div className="vk-wall-feed">
          <div className="vk-wall-tabs" aria-hidden="true"><strong>Посты</strong><span>Видео</span></div>
          <div className="vk-wall-post">
            <div className="vk-post-author">
              <img src="/favicon.png" alt="" width="36" height="36" />
              <strong>{COMMUNITY}</strong>
            </div>
            <PostPreview material={material} title={title} text={text} />
            <div className="vk-post-reactions" aria-hidden="true">
              <svg viewBox="0 0 24 24"><path d="M12 20s-8-4.6-8-10a4.3 4.3 0 0 1 8-2 4.3 4.3 0 0 1 8 2c0 5.4-8 10-8 10Z" /></svg>
              <svg viewBox="0 0 24 24"><path d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-7l-4 4v-4H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z" /></svg>
              <svg viewBox="0 0 24 24"><path d="M13 5v4c-6 0-9 3-9 10 2-4 5-5 9-5v4l7-7-7-6Z" /></svg>
            </div>
          </div>
        </div>
        <div className="vk-wall-info" aria-hidden="true">
          <div><strong>Информация о сообществе</strong><p>Официальная страница агентства по обеспечению деятельности мировых судей Красноярского края</p></div>
          <div><strong>Подписчики</strong></div>
        </div>
      </div>
    </div>
  );
}
