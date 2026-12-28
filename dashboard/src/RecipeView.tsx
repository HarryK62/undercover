import type { Recipe, RecipeDiff } from "./api";
import { Diff } from "./Diff";
import { PageHeader, Pending } from "./Page";
import { useResource } from "./useResource";

/** One version of the improver's recipe, and what it changed. */
export function RecipeView({ version }: Readonly<{ version: string }>) {
  const { data: recipes, error: listError } = useResource<Recipe[]>(
    "/api/recipes",
    null,
  );
  const { data: diff, error } = useResource<RecipeDiff>(
    `/api/recipes/${version}/diff`,
    null,
  );
  const recipe = recipes?.find((r) => String(r.version) === version);
  if (!recipe || diff === null) return <Pending error={error ?? listError} />;
  return (
    <section>
      <PageHeader
        title={`Recipe ${version}`}
        back={{ href: "#/improvement", label: "improvement" }}
      >
        {recipe.reason}
      </PageHeader>
      {diff.based_on !== null && (
        <div className="panel">
          <h2>What changed from recipe {diff.based_on}</h2>
          <Diff lines={diff.lines} />
        </div>
      )}
      <div className="panel">
        <h2>The recipe</h2>
        <pre className="instructions">{recipe.recipe}</pre>
      </div>
    </section>
  );
}
