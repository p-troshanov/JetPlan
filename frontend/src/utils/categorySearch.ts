// frontend/src/utils/categorySearch.ts
// Нормализует и фильтрует проекты для доступного поиска в форме задачи.
import type { Category } from '@/types'


export const categorySearchText = (category: Category) => (
  [category.name, category.subcategory]
    .filter(Boolean)
    .join(' ')
    .normalize('NFKC')
    .toLocaleLowerCase('ru-RU')
)

export const filterTaskCategories = (categories: Category[], query: string) => {
  const normalizedQuery = query.normalize('NFKC').trim().toLocaleLowerCase('ru-RU')
  if (!normalizedQuery) return categories
  return categories.filter((category) => categorySearchText(category).includes(normalizedQuery))
}

// Текущий проект идёт первым, остальные сохраняют исходный порядок.
export function taskProjectOptions(categories: Category[], selected: string, query: string) {
  const options: Category[] = [{ id: '', name: 'Без проекта', category_type: 'none', user_id: '' }, ...categories]
  const current = options.findIndex(item => item.id === selected)
  if (current > 0) options.unshift(...options.splice(current, 1))
  return filterTaskCategories(options, query)
}
